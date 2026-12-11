"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.links; this mixin forwards to it."""

from ui.window.controllers.links import LinksController, ToolCard  # noqa: F401  (ToolCard is imported from here)


class LinksMixin:
    @property
    def _links(self):
        ctrl = self.__dict__.get("__links_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__links_ctrl"] = LinksController(self)
        return ctrl

    def _build_tools_page(self):
        return self._links._build_tools_page()

    def _build_tool_section(self, title, items):
        return self._links._build_tool_section(title, items)

    def _build_tool_card(self, icon_name, title, description, on_click):
        return self._links._build_tool_card(icon_name, title, description, on_click)

    def _open_cookie_profiles_dialog(self):
        return self._links._open_cookie_profiles_dialog()

    def _open_url_in_browser(self, url):
        return self._links._open_url_in_browser(url)

    def _on_card_fix(self, url, action_id):
        return self._links._on_card_fix(url, action_id)

    def _retry_as_file(self, item_id):
        return self._links._retry_as_file(item_id)

    def _add_link_as_file(self, url):
        return self._links._add_link_as_file(url)

    def _on_fix_action(self, action_id, item_id):
        return self._links._on_fix_action(action_id, item_id)

    def _open_login_browser(self):
        return self._links._open_login_browser()

    def _open_media_inspector(self):
        return self._links._open_media_inspector()

    def _open_metadata_editor(self):
        return self._links._open_metadata_editor()

    def _open_ffprobe(self):
        return self._links._open_ffprobe()

    def _open_duplicate_file_finder(self):
        return self._links._open_duplicate_file_finder()

    def _open_audio_processing(self, files=None):
        return self._links._open_audio_processing(files)

    def _open_video_processing(self, files=None):
        return self._links._open_video_processing(files)

    def _show_tool_dialog(self, dialog, files=None):
        return self._links._show_tool_dialog(dialog, files)

    def _export_diagnostic_bundle(self):
        return self._links._export_diagnostic_bundle()

    def _cleanup_orphaned_partials(self):
        return self._links._cleanup_orphaned_partials()

    def _build_settings_page(self):
        return self._links._build_settings_page()

    def _refresh_settings_marks(self):
        return self._links._refresh_settings_marks()

    def _settings_tab_texts(self):
        return self._links._settings_tab_texts()

    def _settings_search_matches(self, query):
        return self._links._settings_search_matches(query)

    def _on_settings_search(self, text):
        return self._links._on_settings_search(text)

    def _focus_settings_search(self):
        return self._links._focus_settings_search()

    def _save_subscriptions(self):
        return self._links._save_subscriptions()

    def _find_subscription(self, sub_id):
        return self._links._find_subscription(sub_id)

    def _open_library_view(self):
        return self._links._open_library_view()

    def _open_subscriptions(self, default_url=""):
        return self._links._open_subscriptions(default_url)

    def _check_due_subscriptions(self):
        return self._links._check_due_subscriptions()

    def _check_subscription(self, sub_id, manual=False):
        return self._links._check_subscription(sub_id, manual)

    def _on_subscription_checked(self, sub_id, result, manual=False):
        return self._links._on_subscription_checked(sub_id, result, manual)

    def _review_subscription(self, sub_id):
        return self._links._review_subscription(sub_id)

    def _start_subscription_queue(self, sub):
        return self._links._start_subscription_queue(sub)
