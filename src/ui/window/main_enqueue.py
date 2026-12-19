"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.enqueue; this mixin forwards to it."""

from ui.window.controllers.enqueue import EnqueueController


class EnqueueMixin:
    @property
    def _enqueue(self):
        ctrl = self.__dict__.get("__enqueue_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__enqueue_ctrl"] = EnqueueController(self)
        return ctrl

    def _open_site_grabber(self, start_url=""):
        return self._enqueue._open_site_grabber(start_url)

    def _send_torrent_links(self):
        return self._enqueue._send_torrent_links()

    def _add_all_to_queue(self):
        return self._enqueue._add_all_to_queue()

    def _batch_tabs(self):
        return self._enqueue._batch_tabs()

    def _quick_download(self, url):
        return self._enqueue._quick_download(url)

    def _download_selected(self):
        return self._enqueue._download_selected()

    def _refresh_selection_button(self):
        return self._enqueue._refresh_selection_button()

    def _enqueue_batch(self, is_private, added, skipped_invalid, skipped_duplicate, skipped_by_rules):
        return self._enqueue._enqueue_batch(is_private, added, skipped_invalid, skipped_duplicate, skipped_by_rules)

    def _tag_package(self, job):
        return self._enqueue._tag_package(job)

    def _finish_add_all(self, added, skipped_invalid, skipped_duplicate, skipped_by_rules):
        return self._enqueue._finish_add_all(added, skipped_invalid, skipped_duplicate, skipped_by_rules)

    def _choose_playlist_downloads(self):
        return self._enqueue._choose_playlist_downloads()

    def _playlist_dry_run_specs(self):
        return self._enqueue._playlist_dry_run_specs()

    def _estimate_batch_bytes(self):
        return self._enqueue._estimate_batch_bytes()

    def _enqueue_playlist_group(
        self, tab, result, base_folder, private=False, selected_range=None, naming_template=None
    ):
        return self._enqueue._enqueue_playlist_group(tab, result, base_folder, private, selected_range, naming_template)

    def _enqueue_selected_playlist_entries(
        self, tab, result, base_folder, private=False, selected_entries=None, naming_template=None
    ):
        return self._enqueue._enqueue_selected_playlist_entries(
            tab, result, base_folder, private, selected_entries, naming_template
        )

    def _enqueue_selected_playlist_video(self, tab, result, base_folder, private=False, naming_template=None):
        return self._enqueue._enqueue_selected_playlist_video(tab, result, base_folder, private, naming_template)
