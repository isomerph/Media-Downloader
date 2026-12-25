"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.events; this mixin forwards to it."""

from ui.window.controllers.events import EventsController


class EventsMixin:
    @property
    def _events(self):
        ctrl = self.__dict__.get("__events_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__events_ctrl"] = EventsController(self)
        return ctrl

    def _handle_cli_args(self, args, show_page=True):
        return self._events._handle_cli_args(args, show_page)

    def _on_second_launch(self, args):
        return self._events._on_second_launch(args)

    def _check_saved_queue_state(self):
        return self._events._check_saved_queue_state()

    def _auto_save(self):
        return self._events._auto_save()

    def _handle_history_action(self, action, entry):
        return self._events._handle_history_action(action, entry)

    def _redownload_from_history(self, urls):
        return self._events._redownload_from_history(urls)

    def _open_dependency_wizard(self):
        return self._events._open_dependency_wizard()

    def _auto_clean_stale_partials(self):
        return self._events._auto_clean_stale_partials()

    def _auto_clean_stale_daily(self):
        if self.settings.get("auto_clean_stale_daily", False):
            self._events._auto_clean_stale_partials()

    def _on_auto_clean_done(self, moved):
        return self._events._on_auto_clean_done(moved)

    def _startup_dependency_check(self):
        return self._events._startup_dependency_check()

    def _on_startup_dependencies_ready(self, results):
        return self._events._on_startup_dependencies_ready(results)

    def _manual_dependency_check(self):
        return self._events._manual_dependency_check()

    def _show_stats(self):
        return self._events._show_stats()

    def _open_supported_sites(self, initial_filter=""):
        return self._events._open_supported_sites(initial_filter)

    def _apply_window_level_settings(self, s):
        return self._events._apply_window_level_settings(s)
