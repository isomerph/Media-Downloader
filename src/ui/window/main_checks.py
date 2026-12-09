"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.checks; this mixin forwards to it."""

from ui.window.controllers.checks import ChecksController


class ChecksMixin:
    @property
    def _checks(self):
        ctrl = self.__dict__.get("__checks_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__checks_ctrl"] = ChecksController(self)
        return ctrl

    def _reset_tab_filters(self, url):
        self._checks._reset_tab_filters(url)

    def _refresh_format_summary(self):
        self._checks._refresh_format_summary()

    def _build_commands(self):
        return self._checks._build_commands()

    def _open_appearance_dialog(self):
        self._checks._open_appearance_dialog()

    def _open_raw_options(self):
        self._checks._open_raw_options()

    def _apply_ui_level(self, level):
        self._checks._apply_ui_level(level)

    def _on_ui_level_changed(self, level):
        self._checks._on_ui_level_changed(level)

    def _sync_simple_picker(self):
        self._checks._sync_simple_picker()

    def _on_simple_quality(self, quality):
        self._checks._on_simple_quality(quality)

    def _on_simple_container(self, container):
        self._checks._on_simple_container(container)

    def _on_tab_check_complete(self, url, result, expected_tab=None):
        self._checks._on_tab_check_complete(url, result, expected_tab)
