"""Appearance and window effects (split out of tools)."""

import copy
import sys
from collections.abc import Callable

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPointF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.base import THEMES, tr
from core.theme import dynamic_color as dc
from core.theme import presets
from ui.toolkit import glass
from ui.toolkit import kit as motion
from ui.toolkit.kit import ChipGroup, ExpressiveDialog, Segmented, Switch, TextField, _animate

SOURCES = (
    ("default", "Default"),
    ("preset", "Preset"),
    ("color", "Colour"),
    ("system", "Windows"),
    ("wallpaper", "Wallpaper"),
)


GLASS_STRENGTHS = (("subtle", "Subtle"), ("balanced", "Balanced"), ("bold", "Bold"))


MATERIALS = (("none", "None"), ("mica", "Mica"), ("mica_alt", "Mica Alt"), ("acrylic", "Acrylic"))


DEFAULTS = {
    "accent_source": "default",
    "accent_color": dc.DEFAULT_SEED,
    "accent_variant": "tonal_spot",
    "accent_contrast": 0.0,
    "window_material": "none",
    "fx_titlebar": True,
    "fx_theme_fade": True,
    "fx_window_fade": True,
    "theme_preset": presets.DEFAULT_PRESET,
    "glass_strength": "bold",
    "reduce_transparency": False,
}


SETTING_KEYS = tuple(DEFAULTS)


# The palette every override starts from. Captured once, before anything mutates THEMES.
_BASE_THEMES = copy.deepcopy(THEMES)


def _tr(text: str) -> str:
    return tr(text, "MainWindow")


DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19


DWMWA_USE_IMMERSIVE_DARK_MODE = 20


DWMWA_WINDOW_CORNER_PREFERENCE = 33


DWMWA_BORDER_COLOR = 34


DWMWA_CAPTION_COLOR = 35


DWMWA_TEXT_COLOR = 36


DWMWA_SYSTEMBACKDROP_TYPE = 38


DWMWA_MICA_EFFECT = 1029


_BACKDROP = {"none": 1, "mica": 2, "acrylic": 3, "mica_alt": 4}


def colorref(hex_value: str) -> int:
    """'#RRGGBB' -> 0x00BBGGRR as Windows wants it."""
    h = dc.normalize_hex(hex_value, "#000000")
    return int(h[5:7], 16) << 16 | int(h[3:5], 16) << 8 | int(h[1:3], 16)


def windows_build() -> int:
    if not sys.platform.startswith("win"):
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:  # noqa: BLE001
        return 0


def _dwm_set(hwnd: int, attribute: int, value: int) -> bool:
    """One DwmSetWindowAttribute call. False on any failure; never raises."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes

        data = ctypes.c_int(int(value))
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        return dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0
    except Exception:  # noqa: BLE001
        return False


def _extend_frame(hwnd: int, on: bool) -> bool:
    """Let the backdrop show through the client area ("sheet of glass")."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class MARGINS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]

        m = MARGINS(-1, -1, -1, -1) if on else MARGINS(0, 0, 0, 0)
        dwm = ctypes.windll.dwmapi
        dwm.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(MARGINS)]
        dwm.DwmExtendFrameIntoClientArea.restype = ctypes.c_long
        return dwm.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(m)) == 0
    except Exception:  # noqa: BLE001
        return False


class WindowEffects:
    """Static helpers; `build` and the two DWM callables are injectable for tests."""

    dwm_set: Callable[[int, int, int], bool] = staticmethod(_dwm_set)
    extend: Callable[[int, bool], bool] = staticmethod(_extend_frame)
    build_getter: Callable[[], int] = staticmethod(windows_build)

    @classmethod
    def support(cls) -> dict[str, bool]:
        b = cls.build_getter()
        return {
            "backdrop": b >= 22621,
            "mica_legacy": 22000 <= b < 22621,
            "titlebar": b >= 17763,
            "caption_colors": b >= 22000,
            "corners": b >= 22000,
        }

    @classmethod
    def material_supported(cls) -> bool:
        s = cls.support()
        return s["backdrop"] or s["mica_legacy"]

    @classmethod
    def set_material(cls, hwnd: int, material: str) -> bool:
        s = cls.support()
        material = material if material in _BACKDROP else "none"
        if s["backdrop"]:
            ok = cls.dwm_set(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, _BACKDROP[material])
        elif s["mica_legacy"] and material in ("mica", "mica_alt"):
            ok = cls.dwm_set(hwnd, DWMWA_MICA_EFFECT, 1)
        elif s["mica_legacy"]:
            ok = cls.dwm_set(hwnd, DWMWA_MICA_EFFECT, 0)
        else:
            return False
        cls.extend(hwnd, material != "none")
        return ok

    @classmethod
    def set_titlebar(
        cls, hwnd: int, dark: bool, caption: str | None = None, text: str | None = None, border: str | None = None
    ) -> bool:
        s = cls.support()
        if not s["titlebar"]:
            return False
        ok = cls.dwm_set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, int(dark)) or cls.dwm_set(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, int(dark)
        )
        if s["caption_colors"]:
            DEFAULT = 0xFFFFFFFF
            cls.dwm_set(hwnd, DWMWA_CAPTION_COLOR, colorref(caption) if caption else DEFAULT)
            cls.dwm_set(hwnd, DWMWA_TEXT_COLOR, colorref(text) if text else DEFAULT)
            cls.dwm_set(hwnd, DWMWA_BORDER_COLOR, colorref(border) if border else DEFAULT)
        return ok

    @classmethod
    def set_corners(cls, hwnd: int, rounded: bool = True) -> bool:
        return cls.support()["corners"] and cls.dwm_set(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, 2 if rounded else 1)


def mica_overlay(palette: dict, material: str) -> str:
    """QSS appended to the app stylesheet so the backdrop shows through. Cards,
    dialogs and inputs keep their own opaque fills."""
    alpha = 0.55 if material == "acrylic" else 0.40
    from core.base import with_alpha

    side = with_alpha(palette["surface_container_low"], alpha)
    return f"""
    /* ---- window material ---- */
    QMainWindow, QWidget#pageRoot, QScrollArea, QMenuBar, QStatusBar {{ background: transparent; }}
    #sidebar, #topBar {{ background: {side}; }}
    """


class _EntranceFilter(QObject):
    """First Show: fade the window in, and re-apply the DWM attributes (the native
    window may not have existed when the theme was first applied)."""

    def __init__(self, manager: "AppearanceManager"):
        super().__init__(manager.window)
        self.manager = manager
        self.done = False

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.manager.window and event.type() == QEvent.Show and not self.done:
            self.done = True
            self.manager.apply_window(self.manager.theme_name())
            self.manager.fade_in_window()
        return False


class _ThemeVeil(QWidget):
    def __init__(self, parent: QWidget, snapshot):
        super().__init__(parent)
        self._snapshot = snapshot
        self.progress = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()

    def set_progress(self, value: float) -> None:
        self.progress = value
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setOpacity(max(0.0, 1.0 - self.progress))
        painter.drawPixmap(QPointF(0, 0), self._snapshot)
        painter.end()


class AppearanceManager(QObject):
    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self.unavailable_reason = ""
        self.last_result: dict[str, bool] = {}
        self._wallpaper_seed: str | None = None
        self._anim = None
        self._entrance: _EntranceFilter | None = None

    # -- settings -------------------------------------------------------------------

    def get(self, key: str):
        value = self.window.settings.get(key, DEFAULTS[key])
        default = DEFAULTS[key]
        if key == "accent_source":
            return value if value in dict(SOURCES) else default
        if key == "window_material":
            return value if value in dict(MATERIALS) else default
        if key == "theme_preset":
            return value if value in presets.PRESETS else default
        if key == "glass_strength":
            return value if value in dict(GLASS_STRENGTHS) else default
        if key == "accent_variant":
            return value if value in dict(dc.VARIANTS) else default
        if key == "accent_color":
            return dc.normalize_hex(value, default)
        if key == "accent_contrast":
            try:
                return max(0.0, min(1.0, float(value)))
            except (TypeError, ValueError):
                return default
        return bool(value)

    def set(self, key: str, value) -> None:
        self.window.settings[key] = value

    def snapshot(self) -> dict:
        return {k: self.window.settings.get(k, DEFAULTS[k]) for k in SETTING_KEYS}

    def restore(self, values: dict) -> None:
        for key, value in values.items():
            self.window.settings[key] = value

    def theme_name(self) -> str:
        return "dark" if getattr(self.window, "dark_mode", False) else "light"

    def install(self) -> None:
        if self._entrance is None:
            self._entrance = _EntranceFilter(self)
            self.window.installEventFilter(self._entrance)

    # -- colour ---------------------------------------------------------------------

    def current_seed(self) -> str | None:
        source = self.get("accent_source")
        if source in ("default", "preset"):
            return None
        if source == "system":
            return dc.windows_accent() or self.get("accent_color")
        if source == "wallpaper":
            return self.wallpaper_seed() or self.get("accent_color")
        return self.get("accent_color")

    def wallpaper_seed(self, force: bool = False) -> str | None:
        if self._wallpaper_seed is not None and not force:
            return self._wallpaper_seed
        path = dc.wallpaper_path()
        if not path:
            return None
        image = QImage(path)
        if image.isNull():
            return None
        image = image.scaled(48, 48, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB32)
        pixels = []
        for y in range(image.height()):
            for x in range(image.width()):
                c = image.pixelColor(x, y)
                pixels.append((c.red(), c.green(), c.blue()))
        self._wallpaper_seed = dc.seed_from_pixels(pixels)
        return self._wallpaper_seed

    def refresh_palettes(self) -> None:
        """Rewrite THEMES in place (everything that reads palette() sees it).
        Call before the stylesheet is built."""
        self.unavailable_reason = ""
        seed = self.current_seed()
        target = copy.deepcopy(_BASE_THEMES)
        if self.get("accent_source") == "preset":
            target = presets.apply_preset(target, self.get("theme_preset"))
        if seed:
            try:
                target = dc.overlay(target, seed, self.get("accent_variant"), self.get("accent_contrast"))
            except dc.DynamicColorUnavailable as error:
                self.unavailable_reason = str(error)
        for name, palette in target.items():
            THEMES[name].clear()
            THEMES[name].update(palette)

    def fast_preview(self) -> None:
        """Instant, cheap preview: rewrite the palettes and repaint.

        Custom-painted widgets read the palette while painting, so a plain
        update() (about 5 ms) recolours them. Standard widgets still wait
        for the stylesheet, which the dialog applies once the user pauses."""
        self.refresh_palettes()
        motion.reset_cache()
        app = QApplication.instance()
        if app is not None:
            for widget in app.allWidgets():
                widget.update()

    # -- window ---------------------------------------------------------------------

    def material(self) -> str:
        material = self.get("window_material")
        return material if material != "none" and WindowEffects.material_supported() else "none"

    def decorate(self, stylesheet: str) -> str:
        material = self.material()
        glass.set_strength(self.get("glass_strength"))
        glass.set_reduce_transparency(self.get("reduce_transparency"))
        palette = THEMES[self.theme_name()]
        out = stylesheet
        if material != "none":
            out += mica_overlay(palette, material)
        return out + glass.glass_qss(palette, material != "none")

    def apply_window(self, theme_name: str) -> dict[str, bool]:
        """Push material, title-bar colours and corners to the native window."""
        result = {"material": False, "titlebar": False, "corners": False}
        window = self.window
        want_glass = self.material() != "none"
        if window.testAttribute(Qt.WA_TranslucentBackground) != want_glass:
            window.setAttribute(Qt.WA_TranslucentBackground, want_glass)
            if window.isVisible():  # Qt applies the attribute on re-show
                window.hide()
                window.show()
        try:
            hwnd = int(window.winId())
        except Exception:  # noqa: BLE001
            self.last_result = result
            return result
        palette = THEMES[theme_name]
        result["material"] = WindowEffects.set_material(hwnd, self.material())
        if self.get("fx_titlebar"):
            result["titlebar"] = WindowEffects.set_titlebar(
                hwnd, theme_name == "dark", palette["surface_container_low"], palette["fg"], palette["outline_variant"]
            )
        else:
            result["titlebar"] = WindowEffects.set_titlebar(hwnd, theme_name == "dark")
        result["corners"] = WindowEffects.set_corners(hwnd, True)
        self.last_result = result
        return result

    # -- motion ---------------------------------------------------------------------

    def begin_fade(self) -> _ThemeVeil | None:
        window = self.window
        if not self.get("fx_theme_fade") or motion.reduced() or not window.isVisible():
            return None
        return _ThemeVeil(window, window.grab())

    def end_fade(self, veil: _ThemeVeil | None) -> None:
        if veil is None:
            return
        veil.setGeometry(self.window.rect())
        veil.raise_()
        self._anim = _animate(self, 0.0, 1.0, "standard", veil.set_progress, veil.deleteLater)

    def fade_in_window(self) -> None:
        if not self.get("fx_window_fade") or motion.reduced():
            return
        window = self.window
        window.setWindowOpacity(0.0)
        self._anim = _animate(self, 0.0, 1.0, "emphasized", window.setWindowOpacity)


class AppearanceDialog(ExpressiveDialog):
    """Changes preview live; Cancel puts everything back."""

    def __init__(self, manager: AppearanceManager, parent: QWidget | None = None):
        super().__init__(parent, _tr("Colour and effects"), width=740, icon="palette")
        self.manager = manager
        self._original = manager.snapshot()
        self._busy = True
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(700)
        self._preview_timer.timeout.connect(self.flush_preview)
        m = manager
        # The dialog is tall, so its content scrolls on small screens.
        content = QWidget()
        content.setObjectName("pageRoot")
        content.setStyleSheet("QWidget#pageRoot { background: transparent; }")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 8, 0)
        body.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        scroll.setWidget(content)
        scroll.setMaximumHeight(640)
        scroll.setMinimumHeight(420)
        self.body_layout.addWidget(scroll, 1)

        body.addWidget(self._title(_tr("Colour")))
        self.source = Segmented([(k, _tr(v)) for k, v in SOURCES], m.get("accent_source"))
        self.source.valueChanged.connect(lambda v: self._set("accent_source", v))
        body.addWidget(self.source, 0, Qt.AlignLeft)

        self.presets = ChipGroup(exclusive=True)
        for name, hex_value in dc.SEED_PRESETS:
            self.presets.addChip(hex_value, _tr(name))
        if m.get("accent_color") in dict((h, n) for n, h in dc.SEED_PRESETS):
            self.presets.setValue(m.get("accent_color"))
        self.presets.valueChanged.connect(self._on_preset)
        body.addWidget(self.presets)
        self.theme_presets = ChipGroup(exclusive=True)
        for ident, info in presets.PRESETS.items():
            self.theme_presets.addChip(ident, _tr(info["label"]))
        self.theme_presets.setValue(m.get("theme_preset"))
        self.theme_presets.valueChanged.connect(self._on_theme_preset)
        body.addWidget(self.theme_presets)
        self.hex_field = TextField(_tr("Custom colour (hex)"), text=m.get("accent_color"), icon="palette")
        self.hex_field.textChanged.connect(self._on_hex)
        body.addWidget(self.hex_field)

        self.variant = ChipGroup(exclusive=True)
        for key, label in dc.VARIANTS:
            self.variant.addChip(key, _tr(label))
        self.variant.setValue(m.get("accent_variant"))
        self.variant.valueChanged.connect(lambda v: self._set("accent_variant", v))
        body.addWidget(self.variant)
        self.contrast = Segmented(
            [(c, _tr(n)) for c, n in dc.CONTRASTS], self._nearest_contrast(m.get("accent_contrast"))
        )
        self.contrast.valueChanged.connect(lambda v: self._set("accent_contrast", float(v)))
        body.addWidget(self.contrast, 0, Qt.AlignLeft)
        self.colour_note = QLabel("")
        self.colour_note.setWordWrap(True)
        self.colour_note.setProperty("role", "muted")
        body.addWidget(self.colour_note)

        body.addWidget(self._title(_tr("Window material")))
        self.material = Segmented([(k, _tr(v)) for k, v in MATERIALS], m.get("window_material"))
        self.material.valueChanged.connect(lambda v: self._set("window_material", v))
        body.addWidget(self.material, 0, Qt.AlignLeft)
        self.material_note = QLabel("")
        self.material_note.setWordWrap(True)
        self.material_note.setProperty("role", "muted")
        body.addWidget(self.material_note)

        body.addWidget(self._title(_tr("Glass")))
        self.glass = Segmented([(k, _tr(v)) for k, v in GLASS_STRENGTHS], m.get("glass_strength"))
        self.glass.valueChanged.connect(lambda v: self._set("glass_strength", v))
        body.addWidget(self.glass, 0, Qt.AlignLeft)

        body.addWidget(self._title(_tr("Effects")))
        self.switches: dict[str, Switch] = {}
        for key, label in (
            ("reduce_transparency", "Reduce transparency (solid surfaces)"),
            ("fx_titlebar", "Colour the title bar to match"),
            ("fx_theme_fade", "Fade between light and dark"),
            ("fx_window_fade", "Fade the window in when it opens"),
        ):
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(QLabel(_tr(label)), 1)
            switch = Switch(m.get(key))
            switch.toggled.connect(lambda on, k=key: self._set(k, bool(on)))
            self.switches[key] = switch
            lay.addWidget(switch)
            body.addWidget(row)

        self.add_button(_tr("Reset"), "text", on_click=self._reset)
        self.add_button(_tr("Cancel"), "text", role="reject")
        self.add_button(_tr("Save"), "accent", role="accept", default=True)
        self._busy = False
        self._refresh_notes()

    @staticmethod
    def _nearest_contrast(value: float) -> float:
        return min((c for c, _ in dc.CONTRASTS), key=lambda c: abs(c - float(value)))

    @staticmethod
    def _title(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "subtitle")
        return label

    def _set(self, key: str, value) -> None:
        if self._busy:
            return
        self.manager.set(key, value)
        self._preview()

    def _on_preset(self, hex_value) -> None:
        if self._busy:
            return
        self._busy = True
        self.hex_field.setText(str(hex_value))
        self._busy = False
        self.manager.set("accent_color", str(hex_value))
        if self.manager.get("accent_source") == "default":
            self.source.setValue("color", emit=False)
            self.manager.set("accent_source", "color")
        self._preview()

    def _on_theme_preset(self, ident) -> None:
        if self._busy:
            return
        self.manager.set("theme_preset", str(ident))
        self.manager.set("accent_source", "preset")
        self._busy = True
        self.source.setValue("preset", emit=False)
        self._busy = False
        self._preview()

    def _on_hex(self, text: str) -> None:
        if self._busy:
            return
        value = dc.normalize_hex(text, None)
        self.hex_field.set_error("" if value or not text.strip() else _tr("Use six hex digits, like #1A73E8"))
        if not value:
            return
        self.manager.set("accent_color", value)
        if self.manager.get("accent_source") == "default":
            self.source.setValue("color", emit=False)
            self.manager.set("accent_source", "color")
        self._busy = True
        self.presets.setValues([value] if value in dict((h, n) for n, h in dc.SEED_PRESETS) else [])
        self._busy = False
        self._preview()

    def _preview(self) -> None:
        """Show the change at once with a cheap repaint, then restyle the whole
        app (slow) only after the user has paused, merging a burst into one."""
        self.manager.fast_preview()
        self._refresh_notes()
        self._preview_timer.start()

    def flush_preview(self) -> None:
        self._preview_timer.stop()
        window = self.manager.window
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            window._apply_theme(window.dark_mode)
        finally:
            QApplication.restoreOverrideCursor()
        self._refresh_notes()

    def _refresh_notes(self) -> None:
        m = self.manager
        source = m.get("accent_source")
        usable = source not in ("default", "preset")
        self.theme_presets.setEnabled(source == "preset")
        self.presets.setEnabled(usable)
        self.hex_field.setEnabled(source == "color")
        self.variant.setEnabled(usable)
        self.contrast.setEnabled(usable)
        notes = []
        if m.unavailable_reason:
            notes.append(m.unavailable_reason)
        if source == "system" and dc.windows_accent() is None:
            notes.append(_tr("The Windows accent colour is not available here; the chosen colour is used."))
        if source == "wallpaper" and m.wallpaper_seed() is None:
            notes.append(_tr("Could not read the wallpaper; the chosen colour is used."))
        if source == "preset":
            info = presets.get_preset(m.get("theme_preset"))
            if info and info["mode"] != m.theme_name():
                notes.append(
                    tr("This preset is a {mode} theme; switch to {mode} mode to see it.", "MainWindow").format(
                        mode=info["mode"]
                    )
                )
        if source not in ("default", "preset"):
            notes.append(tr("Seed colour: {c}", "MainWindow").format(c=m.current_seed()))
        self.colour_note.setText("  ".join(notes))
        supported = WindowEffects.material_supported()
        for key, _ in MATERIALS[1:]:
            self.material.setValueEnabled(key, supported)
        if supported:
            self.material_note.setText(_tr("Mica needs Windows 11. If the window turns black or blank, choose None."))
        else:
            self.material_note.setText(_tr("Window materials need Windows 11 (build 22000 or newer)."))

    def _reset(self) -> None:
        self._busy = True
        for key, value in DEFAULTS.items():
            self.manager.set(key, value)
        self.source.setValue("default", emit=False)
        self.variant.setValue("tonal_spot")
        self.contrast.setValue(0.0, emit=False)
        self.material.setValue("none", emit=False)
        self.hex_field.setText(DEFAULTS["accent_color"])
        self.theme_presets.setValue(DEFAULTS["theme_preset"])
        self.glass.setValue(DEFAULTS["glass_strength"], emit=False)
        for key, switch in self.switches.items():
            switch.setChecked(DEFAULTS[key])
        self._busy = False
        self._preview()

    def accept(self) -> None:
        if self._preview_timer.isActive():
            self.flush_preview()
        super().accept()

    def reject(self) -> None:
        self._preview_timer.stop()
        self.manager.restore(self._original)
        window = self.manager.window
        window._apply_theme(window.dark_mode)
        super().reject()
