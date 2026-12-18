"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.pages; this mixin forwards to it."""

from ui.window.controllers.pages import PagesController


class PagesMixin:
    NAV_WIDE, NAV_NARROW, NAV_AUTO_COLLAPSE_BELOW = 200, 68, 900

    @property
    def _pages(self):
        ctrl = self.__dict__.get("__pages_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__pages_ctrl"] = PagesController(self)
        return ctrl

    def _build_menu(self):
        return self._pages._build_menu()

    def _open_user_guide(self):
        return self._pages._open_user_guide()

    def _replay_first_run_tour(self):
        return self._pages._replay_first_run_tour()

    def _build_ui(self):
        return self._pages._build_ui()

    def _build_sidebar(self):
        return self._pages._build_sidebar()

    def _set_nav_collapsed(self, collapsed, remember=False):
        return self._pages._set_nav_collapsed(collapsed, remember)

    def _refresh_nav_toggle_icon(self):
        return self._pages._refresh_nav_toggle_icon()

    def _auto_collapse_nav(self, width):
        return self._pages._auto_collapse_nav(width)

    def _add_torrent_history(self, entry):
        return self._pages._add_torrent_history(entry)

    def _show_torrent_in_history(self, name):
        return self._pages._show_torrent_in_history(name)

    def _queue_feed_items(self, urls, folder):
        return self._pages._queue_feed_items(urls, folder)

    def _show_page(self, name):
        return self._pages._show_page(name)

    def _refresh_nav_icons(self, *_args):
        return self._pages._refresh_nav_icons(*_args)

    def _refresh_tool_card_icons(self, *_args):
        return self._pages._refresh_tool_card_icons(*_args)

    def _refresh_nav_badge(self):
        return self._pages._refresh_nav_badge()

    def _build_top_bar(self):
        return self._pages._build_top_bar()

    def _paste_link_from_clipboard(self):
        return self._pages._paste_link_from_clipboard()

    def _page_header(self, text):
        return self._pages._page_header(text)

    def _build_download_page(self):
        return self._pages._build_download_page()

    def _card_title(self, text):
        return self._pages._card_title(text)

    def _build_url_box(self):
        return self._pages._build_url_box()

    def _build_folder_box(self):
        return self._pages._build_folder_box()

    def _build_queue_page(self):
        return self._pages._build_queue_page()

    def _thumbnail_for_url(self, url):
        return self._pages._thumbnail_for_url(url)

    def _build_torrents_page(self):
        return self._pages._build_torrents_page()

    def _build_feeds_page(self):
        return self._pages._build_feeds_page()

    def _build_history_page(self):
        return self._pages._build_history_page()
