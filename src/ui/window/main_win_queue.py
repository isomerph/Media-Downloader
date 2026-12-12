"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.queue_ctl; this mixin forwards to it."""

from ui.window.controllers.queue_ctl import QueueController


class QueueMixin:
    @property
    def _queue_ctl(self):
        ctrl = self.__dict__.get("__queue_ctl_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__queue_ctl_ctrl"] = QueueController(self)
        return ctrl

    def _maybe_auto_queue_subscription(self):
        return self._queue_ctl._maybe_auto_queue_subscription()

    def _save_settings_now(self):
        return self._queue_ctl._save_settings_now()

    def _refresh_rules_summary(self):
        return self._queue_ctl._refresh_rules_summary()

    def _open_post_rules(self):
        return self._queue_ctl._open_post_rules()

    def _on_post_command_edited(self):
        return self._queue_ctl._on_post_command_edited()

    def _next_settings_search_hit(self):
        return self._queue_ctl._next_settings_search_hit()

    def _show_settings_category(self, name):
        return self._queue_ctl._show_settings_category(name)

    def _settings_page(self, title):
        return self._queue_ctl._settings_page(title)

    def _build_general_settings(self):
        return self._queue_ctl._build_general_settings()

    def _build_safety_settings_group(self):
        return self._queue_ctl._build_safety_settings_group()

    def _build_download_settings(self):
        return self._queue_ctl._build_download_settings()

    def _settings_action_page(self, title, description, actions):
        return self._queue_ctl._settings_action_page(title, description, actions)

    def _build_network_settings(self):
        return self._queue_ctl._build_network_settings()

    def _build_authentication_settings(self):
        return self._queue_ctl._build_authentication_settings()

    def _build_appearance_settings(self):
        return self._queue_ctl._build_appearance_settings()

    def _build_automation_settings(self):
        return self._queue_ctl._build_automation_settings()

    def _build_notifications_settings(self):
        return self._queue_ctl._build_notifications_settings()

    def _build_privacy_settings(self):
        return self._queue_ctl._build_privacy_settings()

    def _build_dependencies_settings(self):
        return self._queue_ctl._build_dependencies_settings()

    def _build_developer_settings(self):
        return self._queue_ctl._build_developer_settings()
