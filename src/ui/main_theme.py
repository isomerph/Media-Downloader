"""ThemeMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""


import kit as theme
import kit as ui_kit
import math
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
)
from core.base import (
    tr,
)
from core.utils import (
    app_update_repo_configured,
)


class ThemeMixin:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    # ------------------------------------------------------------------
    # Theming
    # ------------------------------------------------------------------

    def _glass_options_changed(self) -> None:
        """The OS high-contrast mode (or a glass option) changed: build the stylesheet again, once, after the
        current event (the signal may arrive from inside a paint)."""
        if getattr(self, "_glass_reapply_pending", False):
            return
        self._glass_reapply_pending = True

        def again():
            self._glass_reapply_pending = False
            self._apply_theme(bool(getattr(self, "dark_mode", False)))
        QTimer.singleShot(0, again)

    def _apply_theme(self, dark: bool) -> None:
        if not getattr(self, "_glass_hooked", False):
            import glass
            glass.options_changed().connect(self._glass_options_changed)
            self._glass_hooked = True
        veil = self.appearance.begin_fade()
        self.dark_mode = dark
        name = "dark" if dark else "light"
        self.appearance.refresh_palettes()
        # Item 13: read the font scale on every call so a change made
        # in Settings → Appearance takes effect immediately (the
        # handler re-invokes this method). try/except is belt-and-
        # braces against a hand-edited settings file - validation
        # already coerces to 90/100/115/130, but this method is also
        # called from places (theme sync timer, system-mode auto-switch)
        # that don't go through validation.
        try:
            scale = float(self.settings.get("ui_font_scale", 100)) / 100.0
        except (TypeError, ValueError, OverflowError):
            scale = 1.0
        if not math.isfinite(scale) or scale <= 0:
            scale = 1.0
        qss = self.appearance.decorate(theme.apply_density(
            theme.build_stylesheet(name, scale),
            str(self.settings.get("ui_density", "comfortable")),
        ))
        if qss != getattr(self, "_applied_qss", None):
            QApplication.instance().setStyleSheet(qss)
            self._applied_qss = qss
        ui_kit.set_theme(name)
        self.appearance.apply_window(name)
        self.theme_btn.setText(("\u2600  " + tr("Light mode", "MainWindow")) if dark else ("\U0001f319  " + tr("Dark mode", "MainWindow")))
        # PART 2: layout direction. Applied here so every theme change
        # also re-syncs it; the setting itself is read via .get() because
        # __init__ calls _apply_theme before the Appearance widgets exist.
        try:
            direction = str(self.settings.get("ui_layout_direction", "auto") or "auto").lower()
            if direction == "rtl":
                QApplication.instance().setLayoutDirection(Qt.RightToLeft)
            elif direction == "ltr":
                QApplication.instance().setLayoutDirection(Qt.LeftToRight)
            else:
                QApplication.instance().setLayoutDirection(Qt.LayoutDirectionAuto)
        except Exception:  # noqa: BLE001
            pass
        self.appearance.end_fade(veil)

    def _toggle_theme(self) -> None:
        self.theme_mode = "manual"
        if self.follow_system_check.isChecked():
            self.follow_system_check.blockSignals(True)
            self.follow_system_check.setChecked(False)
            self.follow_system_check.blockSignals(False)
            self._theme_sync_timer.stop()
        self._apply_theme(not self.dark_mode)

    def _on_follow_system_toggled(self, checked: bool) -> None:
        """Follow-system checkbox handler. Sets theme_mode and starts
        or stops the periodic theme-sync timer.

        Called once from __init__ via _build_appearance_box's signal
        wiring, and again whenever the user clicks the checkbox in
        Settings → Appearance.

        When checked: switch to "system" mode and immediately sync
        once (which also starts the 30 s timer via
        _sync_theme_with_system). When unchecked: drop back to
        "manual" and stop the timer so we don't keep polling the OS.
        """
        self.theme_mode = "system" if checked else "manual"
        if checked:
            self._sync_theme_with_system()
        else:
            self._theme_sync_timer.stop()

    def _on_font_scale_changed(self, _index: int) -> None:
        """Item 13: rebuild the stylesheet at the new font scale.

        The stylesheet rebuild is cheap (a few dozen KB of QSS) and
        every widget is already on screen, so there's no flicker.
        Writing to self.settings (not just calling _apply_theme) is
        what makes the choice persist to disk on next autosave /
        closeEvent."""
        pct = self.font_scale_combo.currentData()
        if pct is None:
            return
        self.settings["ui_font_scale"] = int(pct)
        self._apply_theme(self.dark_mode)

    def _detect_system_dark_mode(self) -> bool:
        try:
            import platform
            system = platform.system()
            if system == "Windows":
                import winreg
                key = winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                )
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return value == 0
            if system == "Darwin":
                import subprocess
                result = subprocess.run(
                    ["defaults", "read", "-g", "AppleInterfaceStyle"],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=2,
                )
                return "dark" in result.stdout.lower()
            if system == "Linux":
                # GNOME 42+ / KDE 5.24+ expose a color-scheme hint.
                # gsettings covers GNOME (and KDE if the shim is
                # installed); kreadconfig6 is the KDE-native query.
                import subprocess
                try:
                    result = subprocess.run(
                        ["gsettings", "get",
                         "org.gnome.desktop.interface", "color-scheme"],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=2,
                    )
                    text = (result.stdout or "").lower()
                    if "dark" in text:
                        return True
                    if "light" in text or "default" in text:
                        return False
                except (OSError, subprocess.TimeoutExpired):
                    pass
                try:
                    result = subprocess.run(
                        ["kreadconfig6", "--group", "General",
                         "--key", "ColorScheme"],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=2,
                    )
                    return "dark" in (result.stdout or "").lower()
                except (OSError, subprocess.TimeoutExpired):
                    pass
        except Exception:
            pass
        return self.dark_mode

    def _sync_theme_with_system(self) -> None:
        if self.theme_mode == "system":
            # L18: only re-apply when the detected mode actually
            # changed. _apply_theme rebuilds the whole stylesheet
            # (~100 KB of QSS) and re-tints every icon; doing it every
            # 30 s even when nothing changed caused visible flicker on
            # some compositors and a periodic UI stall on machines
            # with large queues.
            new_dark = self._detect_system_dark_mode()
            if new_dark != self.dark_mode:
                self._apply_theme(new_dark)
        self._theme_sync_timer.start(30000)

    # ------------------------------------------------------------------
    # App-update check guard (H16)
    # ------------------------------------------------------------------

    def _maybe_auto_check_app_update(self) -> None:
        if not app_update_repo_configured():
            self.log(
                "App update check skipped: constants.APP_UPDATE_REPO is still "
                "the shipped placeholder. Set it to the real GitHub "
                "\"owner/repo\" before publishing a release."
            )
            return
        super()._maybe_auto_check_app_update()
