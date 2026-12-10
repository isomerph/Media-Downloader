"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.dialogs; this mixin forwards to it."""

from ui.window.controllers.dialogs import (  # noqa: F401  (ui.main imports it from here)
    TOAST_AVAILABLE,
    DialogsController,
)


class DialogsMixin:
    FINISH_GROUP_SECONDS = 8.0

    @staticmethod
    def _extract_url_candidates(text: str) -> list:
        from core.utils import extract_url_candidates

        return extract_url_candidates(text)

    @property
    def _dialogs(self):
        ctrl = self.__dict__.get("__dialogs_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__dialogs_ctrl"] = DialogsController(self)
        return ctrl

    def _build_log_box(self):
        return self._dialogs._build_log_box()

    def _toast(self, message, level="info", action_text="", on_action=None, duration_ms=None):
        return self._dialogs._toast(message, level, action_text, on_action, duration_ms)

    def _show_banner(self, banner_id, level, message, action_text="", on_action=None):
        return self._dialogs._show_banner(banner_id, level, message, action_text, on_action)

    def _remove_banner(self, banner_id):
        return self._dialogs._remove_banner(banner_id)

    def _dismiss_banner(self, banner_id):
        return self._dialogs._dismiss_banner(banner_id)

    def log(self, message):
        return self._dialogs.log(message)

    def _copy_log(self):
        return self._dialogs._copy_log()

    def _clear_log(self):
        return self._dialogs._clear_log()

    def _browse_folder(self):
        return self._dialogs._browse_folder()

    def _clear_urls(self):
        return self._dialogs._clear_urls()

    def _restore_url_text(self, text):
        return self._dialogs._restore_url_text(text)

    def _offer_history_undo(self, removed):
        return self._dialogs._offer_history_undo(removed)

    def _clean_url_list(self):
        return self._dialogs._clean_url_list()

    def _url_allowed(self, url):
        return self._dialogs._url_allowed(url)

    def _preview_urls(self):
        return self._dialogs._preview_urls()

    def _manage_url_rules(self):
        return self._dialogs._manage_url_rules()

    def _open_search_sites_dialog(self):
        return self._dialogs._open_search_sites_dialog()

    def _on_url_rules_changed(self, rules):
        return self._dialogs._on_url_rules_changed(rules)

    def _insert_url_line(self, url):
        return self._dialogs._insert_url_line(url)

    def _show_url_context_menu(self, pos):
        return self._dialogs._show_url_context_menu(pos)

    def _add_to_ignore_list(self, url):
        return self._dialogs._add_to_ignore_list(url)

    def _manage_ignored_links(self):
        return self._dialogs._manage_ignored_links()

    def _import_urls(self):
        return self._dialogs._import_urls()

    def _open_advanced_options(self, initial_category=""):
        return self._dialogs._open_advanced_options(initial_category)

    def _open_command_palette(self):
        return self._dialogs._open_command_palette()

    def _confirm_enough_space(self, base_folder):
        return self._dialogs._confirm_enough_space(base_folder)

    def _confirm_playlist_dry_run(self, base_folder):
        return self._dialogs._confirm_playlist_dry_run(base_folder)

    def _setup_tray(self):
        return self._dialogs._setup_tray()

    def _refresh_tray_state(self, *_args):
        return self._dialogs._refresh_tray_state(*_args)

    def _do_refresh_tray_state(self):
        return self._dialogs._do_refresh_tray_state()

    def _restore_from_tray(self):
        return self._dialogs._restore_from_tray()

    def _on_tray_activated(self, reason):
        return self._dialogs._on_tray_activated(reason)

    def _exit_application(self):
        return self._dialogs._exit_application()

    def _exit_from_tray(self):
        return self._dialogs._exit_from_tray()

    def _on_item_finished(self, item_id):
        return self._dialogs._on_item_finished(item_id)

    def _show_notification(self, title, message, success):
        return self._dialogs._show_notification(title, message, success)
