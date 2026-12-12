"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.options; this mixin forwards to it."""

from ui.window.controllers.options import OptionsController


class OptionsMixin:
    @staticmethod
    def _distinct_by_video_id(outtmpl: str, duplicate_action: str) -> str:
        """A video chosen with "Download Anyway" shares its title with a file already on disk. Numbering alone left
        the media file and its picture sharing names with the earlier download in some cases, and yt-dlp reuses a
        picture that is already there, so the new file got the old video's cover. The id makes every name unique."""
        if duplicate_action == "anyway" and "%(id)s" not in outtmpl and outtmpl.endswith(".%(ext)s"):
            return outtmpl[: -len(".%(ext)s")] + " [%(id)s].%(ext)s"
        return outtmpl

    @property
    def _options(self):
        ctrl = self.__dict__.get("__options_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__options_ctrl"] = OptionsController(self)
        return ctrl

    def _build_base_options(self, folder, outtmpl):
        return self._options._build_base_options(folder, outtmpl)

    def _selection_needs_ffmpeg(self):
        return self._options._selection_needs_ffmpeg()

    def _site_profile_applied(self, url, tab):
        return self._options._site_profile_applied(url, tab)

    def _set_site_default_for_selected(self):
        return self._options._set_site_default_for_selected()

    def _open_site_rules_dialog(self):
        return self._options._open_site_rules_dialog()

    def _open_site_profiles_dialog(self):
        return self._options._open_site_profiles_dialog()

    def _aux_subfolder_paths(self, folder):
        return self._options._aux_subfolder_paths(folder)

    def _history_video_ids(self):
        return self._options._history_video_ids()

    def _history_urls(self):
        return self._options._history_urls()

    def _history_duplicate(self, url, video_id):
        return self._options._history_duplicate(url, video_id)

    def _duplicate_action(self, url, video_id, title, folder, outtmpl, allow_overwrite=True):
        return self._options._duplicate_action(url, video_id, title, folder, outtmpl, allow_overwrite)

    def _download_settings_snapshot(self, tab, folder):
        return self._options._download_settings_snapshot(tab, folder)

    def _build_download_options(
        self, tab, folder, title_override=None, duplicate_action="download", outtmpl_override=None
    ):
        return self._options._build_download_options(tab, folder, title_override, duplicate_action, outtmpl_override)

    def _effective_base_folder(self, private):
        return self._options._effective_base_folder(private)

    def _resolve_standalone_folder(self, base_folder, website, category_folder=""):
        return self._options._resolve_standalone_folder(base_folder, website, category_folder)

    def _category_folder_for(self, info):
        return self._options._category_folder_for(info)

    def _open_save_folder(self, _unused=""):
        return self._options._open_save_folder(_unused)

    def _current_per_site_request_delay(self, url):
        return self._options._current_per_site_request_delay(url)

    def _current_speed_limit(self, url=""):
        return self._options._current_speed_limit(url)

    def _open_bandwidth_schedule_dialog(self):
        return self._options._open_bandwidth_schedule_dialog()
