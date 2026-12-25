"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.services; this mixin forwards to it."""

from ui.window.controllers.services import (
    WATCH_FOLDER_SETTLE_SECONDS,  # noqa: F401
    ServicesController,
)


class ServicesMixin:
    @property
    def _services(self):
        ctrl = self.__dict__.get("__services_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__services_ctrl"] = ServicesController(self)
        return ctrl

    def _api_controller(self):
        return self._services._api_controller()

    def _on_api_toggled(self, checked):
        self._services._on_api_toggled(checked)

    def _install_browser_integration(self):
        self._services._install_browser_integration()

    def _build_associations_row(self):
        return self._services._build_associations_row()

    def _refresh_associations(self):
        self._services._refresh_associations()

    def _register_associations(self):
        self._services._register_associations()

    def _open_default_setup(self):
        self._services._open_default_setup()

    def _apply_global_hotkey(self):
        return self._services._apply_global_hotkey()

    def _configure_hotkey(self):
        self._services._configure_hotkey()

    def _hotkey_add_clipboard(self):
        return self._services._hotkey_add_clipboard()

    def _after_default_setup(self):
        self._services._after_default_setup()

    def _make_default_after_wizard(self):
        self._services._make_default_after_wizard()

    def _set_lan_access(self, enabled):
        return self._services._set_lan_access(enabled)

    def _set_lan_https(self, enabled):
        return self._services._set_lan_https(enabled)

    def _lan_fingerprint(self):
        return self._services._lan_fingerprint()

    def _open_pairing(self):
        self._services._open_pairing()

    def _open_privacy(self):
        self._services._open_privacy()

    def _refresh_associations_safe(self):
        self._services._refresh_associations_safe()

    def _check_default_setup(self):
        self._services._check_default_setup()

    def _open_default_apps(self):
        self._services._open_default_apps()

    def _rotate_api_token(self):
        self._services._rotate_api_token()

    def _copy_api_token(self):
        self._services._copy_api_token()

    def _on_clipboard_monitor_toggled(self, checked):
        self._services._on_clipboard_monitor_toggled(checked)

    def _poll_clipboard(self):
        self._services._poll_clipboard()

    def _browse_watch_folder(self):
        self._services._browse_watch_folder()

    def _on_watch_folder_toggled(self, checked):
        self._services._on_watch_folder_toggled(checked)

    def _on_watch_folder_path_changed(self, _text):
        self._services._on_watch_folder_path_changed(_text)

    def _setup_metered_detection(self):
        self._services._setup_metered_detection()

    def _on_metered_changed(self, metered):
        self._services._on_metered_changed(metered)

    def _check_battery(self):
        self._services._check_battery()

    def _on_pause_on_battery_toggled(self, checked):
        self._services._on_pause_on_battery_toggled(checked)

    def _on_pause_on_metered_toggled(self, checked):
        self._services._on_pause_on_metered_toggled(checked)

    def _on_webhook_event(self, event_kind, title, success):
        self._services._on_webhook_event(event_kind, title, success)

    def _post_webhook(self, url, payload, proxy=""):
        return self._services._post_webhook(url, payload, proxy)

    def _on_webhook_done(self, event_kind, result):
        self._services._on_webhook_done(event_kind, result)

    def _on_close_behavior_changed(self, _index):
        self._services._on_close_behavior_changed(_index)

    def _on_completion_action_changed(self, _index):
        self._services._on_completion_action_changed(_index)

    def _on_completion_delay_changed(self, value):
        self._services._on_completion_delay_changed(value)

    def _on_webhook_url_changed(self, text):
        self._services._on_webhook_url_changed(text)

    def _on_webhook_events_changed(self, _checked):
        self._services._on_webhook_events_changed(_checked)

    def _on_storage_warning(self, folder, free_bytes):
        self._services._on_storage_warning(folder, free_bytes)

    def _open_storage_cleanup(self, folder):
        self._services._open_storage_cleanup(folder)

    def _refresh_watch_folder_timer(self):
        self._services._refresh_watch_folder_timer()

    def _poll_watch_folder(self):
        self._services._poll_watch_folder()
