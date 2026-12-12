"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.settings; this mixin forwards to it."""

from ui.window.controllers.settings import SettingsController


class SettingsMixin:
    @property
    def _settings_ctl(self):
        ctrl = self.__dict__.get("__settings_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__settings_ctrl"] = SettingsController(self)
        return ctrl

    def _add_reset_button(self, page, stable_id):
        return self._settings_ctl._add_reset_button(page, stable_id)

    def _reset_settings_group(self, stable_id, ask=True):
        return self._settings_ctl._reset_settings_group(stable_id, ask)

    def _show_crash_recovery_report(self):
        return self._settings_ctl._show_crash_recovery_report()

    def _show_developer_log(self):
        return self._settings_ctl._show_developer_log()

    def _browse_settings_folder(self):
        return self._settings_ctl._browse_settings_folder()

    def _build_appearance_box(self):
        return self._settings_ctl._build_appearance_box()

    def _on_density_changed(self, _index):
        return self._settings_ctl._on_density_changed(_index)

    def _on_layout_direction_changed(self, _index):
        return self._settings_ctl._on_layout_direction_changed(_index)

    def _build_automation_box(self):
        return self._settings_ctl._build_automation_box()

    def _build_status_bar(self):
        return self._settings_ctl._build_status_bar()

    def _torrent_activity(self):
        return self._settings_ctl._torrent_activity()

    def _poll_torrent_activity(self):
        return self._settings_ctl._poll_torrent_activity()

    def _update_queue_status_label(self):
        return self._settings_ctl._update_queue_status_label()

    def _on_queue_paused_changed(self, paused):
        return self._settings_ctl._on_queue_paused_changed(paused)

    def _wipe_private_session(self):
        return self._settings_ctl._wipe_private_session()
