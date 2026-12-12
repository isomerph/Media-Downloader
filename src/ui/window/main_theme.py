"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.theme; this mixin forwards to it."""

from core.utils import (
    app_update_repo_configured,
)
from ui.window.controllers.theme import ThemeController


class ThemeMixin:
    def _maybe_auto_check_app_update(self) -> None:
        if not app_update_repo_configured():
            self.log(
                "App update check skipped: constants.APP_UPDATE_REPO is still "
                "the shipped placeholder. Set it to the real GitHub "
                '"owner/repo" before publishing a release.'
            )
            return
        super()._maybe_auto_check_app_update()

    @property
    def _theme(self):
        ctrl = self.__dict__.get("__theme_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__theme_ctrl"] = ThemeController(self)
        return ctrl

    def _glass_options_changed(self):
        return self._theme._glass_options_changed()

    def _apply_theme(self, dark):
        return self._theme._apply_theme(dark)

    def _toggle_theme(self):
        return self._theme._toggle_theme()

    def _on_follow_system_toggled(self, checked):
        return self._theme._on_follow_system_toggled(checked)

    def _on_font_scale_changed(self, _index):
        return self._theme._on_font_scale_changed(_index)

    def _detect_system_dark_mode(self):
        return self._theme._detect_system_dark_mode()

    def _sync_theme_with_system(self):
        return self._theme._sync_theme_with_system()
