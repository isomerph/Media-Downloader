"""UpdateCheckMixin turned into a controller.

The code is in ui.window.controllers.update; this mixin forwards to it."""

from ui.window.controllers.update import (
    UpdateController,
    _ascii_digits,  # noqa: F401
)


class UpdateCheckMixin:
    @property
    def _update(self):
        ctrl = self.__dict__.get("__update_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__update_ctrl"] = UpdateController(self)
        return ctrl

    def _build_update_actions(self):
        self._update._build_update_actions()

    def _build_update_menu(self, help_menu):
        self._update._build_update_menu(help_menu)

    def _on_auto_update_toggled(self, checked):
        self._update._on_auto_update_toggled(checked)

    def _maybe_auto_check_ytdlp_update(self):
        self._update._maybe_auto_check_ytdlp_update()

    def _record_ytdlp_check_timestamp(self):
        self._update._record_ytdlp_check_timestamp()

    def _check_ytdlp_update(self, silent=False, on_success=None):
        self._update._check_ytdlp_update(silent, on_success)

    def _show_update_result(self, current, latest, silent=False):
        self._update._show_update_result(current, latest, silent)

    def _run_ytdlp_update(self):
        self._update._run_ytdlp_update()

    def _on_auto_app_update_toggled(self, checked):
        self._update._on_auto_app_update_toggled(checked)

    def _on_app_update_channel_changed(self, channel):
        self._update._on_app_update_channel_changed(channel)

    def _maybe_auto_check_app_update(self):
        self._update._maybe_auto_check_app_update()

    def _record_app_check_timestamp(self):
        self._update._record_app_check_timestamp()

    def _check_app_update(self, silent=False, on_success=None):
        self._update._check_app_update(silent, on_success)

    def _show_app_update_result(self, current, result, silent=False):
        self._update._show_app_update_result(current, result, silent)

    def _offer_app_update(self, current, release):
        self._update._offer_app_update(current, release)

    def _restore_previous_version(self):
        self._update._restore_previous_version()

    def _run_app_update(self, asset_url, expected_sha256=None):
        self._update._run_app_update(asset_url, expected_sha256)
