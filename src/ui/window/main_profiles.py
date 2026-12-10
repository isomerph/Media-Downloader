"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.profiles; this mixin forwards to it."""

from ui.window.controllers.profiles import ProfilesController


class ProfilesMixin:
    @property
    def _profiles(self):
        ctrl = self.__dict__.get("__profiles_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__profiles_ctrl"] = ProfilesController(self)
        return ctrl

    def _restore_history_tab_settings(self, tab, settings):
        return self._profiles._restore_history_tab_settings(tab, settings)

    def _on_media_type_choice_changed(self, _index):
        return self._profiles._on_media_type_choice_changed(_index)

    def _on_download_preset_changed(self, _index):
        return self._profiles._on_download_preset_changed(_index)

    def _refresh_download_profile_combo(self):
        return self._profiles._refresh_download_profile_combo()

    def _save_download_profile(self):
        return self._profiles._save_download_profile()

    def _manage_download_profiles(self):
        return self._profiles._manage_download_profiles()

    def _apply_download_profile(self, profile_id):
        return self._profiles._apply_download_profile(profile_id)

    def _open_format_dialog(self):
        return self._profiles._open_format_dialog()

    def _refresh_download_reason(self):
        return self._profiles._refresh_download_reason()

    def _sync_package_visibility(self):
        return self._profiles._sync_package_visibility()

    def _update_add_all_button(self):
        return self._profiles._update_add_all_button()

    def _update_add_all_state(self):
        return self._profiles._update_add_all_state()

    def _retry_failed_checks(self):
        return self._profiles._retry_failed_checks()

    def _recheck_url(self, url):
        return self._profiles._recheck_url(url)

    def _on_quality_selected(self, url):
        return self._profiles._on_quality_selected(url)

    def _refresh_all_quality_options(self):
        return self._profiles._refresh_all_quality_options()

    def _apply_preferred_quality_to_all(self):
        return self._profiles._apply_preferred_quality_to_all()

    def _apply_selected_format_to_all(self):
        return self._profiles._apply_selected_format_to_all()

    def _apply_quality_preset_to_all(self, selector):
        return self._profiles._apply_quality_preset_to_all(selector)
