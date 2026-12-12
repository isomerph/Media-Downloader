"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.tabs; this mixin forwards to it."""

from core.history.history_entry import HistoryEntry
from ui.window.controllers.tabs import TabsController


class TabsMixin:
    _ENTRY_THUMB_JOBS = 4

    @staticmethod
    def _entry_thumbnail_url(entry: HistoryEntry) -> str:
        """The picture address for one playlist entry: its own field, else the largest listed, else YouTube's by id."""
        entry = entry or {}
        url = entry.get("thumbnail")
        if not url:
            listed = [t for t in (entry.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
            if listed:
                url = listed[-1]["url"]
        if (
            not url
            and entry.get("id")
            and "youtube" in str(entry.get("ie_key") or entry.get("extractor_key") or "").lower()
        ):
            url = f"https://i.ytimg.com/vi/{entry['id']}/mqdefault.jpg"
        return str(url or "")

    @property
    def _tabs(self):
        ctrl = self.__dict__.get("__tabs_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__tabs_ctrl"] = TabsController(self)
        return ctrl

    def _schedule_scan(self):
        return self._tabs._schedule_scan()

    def _scan_urls(self):
        return self._tabs._scan_urls()

    def _add_video_tab(self, url):
        return self._tabs._add_video_tab(url)

    def _reorder_cards(self, urls):
        return self._tabs._reorder_cards(urls)

    def _remove_video_tab(self, url):
        return self._tabs._remove_video_tab(url)

    def _forget_failed_check(self, url):
        return self._tabs._forget_failed_check(url)

    def _selected_tab(self):
        return self._tabs._selected_tab()

    def _on_card_clicked(self, url):
        return self._tabs._on_card_clicked(url)

    def _on_card_change_format(self, url):
        return self._tabs._on_card_change_format(url)

    def _on_card_more_info(self, url):
        return self._tabs._on_card_more_info(url)

    def _on_selection_changed(self):
        return self._tabs._on_selection_changed()

    def _links_are_all_files(self):
        return self._tabs._links_are_all_files()

    def _sync_file_mode(self):
        return self._tabs._sync_file_mode()

    def _enforce_file_mode_visibility(self):
        return self._tabs._enforce_file_mode_visibility()

    def _file_summary(self, result):
        return self._tabs._file_summary(result)

    def _maybe_fetch_thumbnail(self, url, info):
        return self._tabs._maybe_fetch_thumbnail(url, info)

    def _request_entry_thumbnail(self, video_url, entry):
        return self._tabs._request_entry_thumbnail(video_url, entry)

    def _pump_entry_thumbnails(self):
        return self._tabs._pump_entry_thumbnails()

    def _on_thumbnail_ready(self, url, data, epoch=None):
        return self._tabs._on_thumbnail_ready(url, data, epoch)

    def _fetch_thumbnail_bytes(self, thumb_url, proxy=""):
        return self._tabs._fetch_thumbnail_bytes(thumb_url, proxy)

    def _refresh_card_for_url(self, url):
        return self._tabs._refresh_card_for_url(url)

    def _check_user_constraints_after_check(self, url, result):
        return self._tabs._check_user_constraints_after_check(url, result)
