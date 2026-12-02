"""TabsMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""

from main_helpers import (
    _MAX_THUMBNAIL_BYTES,
)

import time
from PySide6.QtGui import QPixmap
from dialogs import (
    format_summary_text,
)
from lists import LinkCard
from panels import VideoTabWidget
from tools import run_in_background
from typing import Optional
from core.base import (
    tr,
    URL_CACHE_TTL_SECONDS,
    URL_SCAN_DEBOUNCE_MS,
)
from core.utils import (
    check_link_auto,
    checksums_from_text,
    format_size,
    site_support_hint,
)


class TabsMixin:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    # ------------------------------------------------------------------
    # URL scanning (Phase 3: drives link cards)
    # ------------------------------------------------------------------

    def _schedule_scan(self) -> None:
        self._scan_timer.start(URL_SCAN_DEBOUNCE_MS)

    def _scan_urls(self) -> None:
        raw = self.url_text.toPlainText()
        self._expected_sha256 = checksums_from_text(raw)      # "link HASH" lines: checked after the file downloads
        from core import torrent as torrent_core
        torrent_links = torrent_core.torrent_links_from_text(raw)
        self._torrent_links_btn.setVisible(bool(torrent_links))
        if torrent_links:
            self._torrent_links_btn.setText(tr("Add {count} torrent link(s) to Torrents...", "MainWindow").format(count=len(torrent_links)))
        candidates = [c for c in self._extract_url_candidates(raw) if c not in torrent_links]
        urls = [url for url in candidates if self._url_allowed(url)]
        rejected = len(candidates) - len(urls)
        self._url_status_label.setText(
            tr("{count} URL(s) hidden by allow/block rules.", "MainWindow").format(count=rejected)
            if rejected else ""
        )

        for url in list(self.video_tabs.keys()):
            if url not in urls:
                self._remove_video_tab(url)

        for url in urls:
            if url not in self.video_tabs:
                self._add_video_tab(url)

        # Reorder cards to match the URL box order, then re-sync the
        # selection - the selected card may have been removed above.
        self._reorder_cards(urls)
        if self._selected_url not in self.video_tabs:
            self._selected_url = urls[0] if urls else None
        self._link_cards_frame.setVisible(bool(urls))
        self._on_selection_changed()
        self._update_add_all_button()

    def _add_video_tab(self, url: str) -> None:
        # The state-holder tab. Never parented, never added to a layout,
        # never shown - VideoTabWidget's own widgets are what main.py and
        # FormatDialog read from and write to, but they aren't painted.
        tab = VideoTabWidget(url)
        tab.quality_selected.connect(lambda u=url: self._on_quality_selected(u))
        self.video_tabs[url] = tab
        if self._pending_quality_preset:
            tab.apply_preset_format_selector(self._pending_quality_preset)

        # The visible summary card.
        card = LinkCard(url)
        card.clicked.connect(self._on_card_clicked)
        card.change_format_requested.connect(self._on_card_change_format)
        card.more_info_requested.connect(self._on_card_more_info)
        card.fix_requested.connect(self._on_card_fix)
        self._link_cards[url] = card
        self._link_cards_layout.addWidget(card)

        if self._selected_url is None:
            self._selected_url = url

        tab.set_checking()
        card.set_checking()
        self._checking_count += 1
        self._update_add_all_button()

        cached = self._url_cache.get(url)
        if cached is not None and (time.time() - cached[0]) < URL_CACHE_TTL_SECONDS:
            self._on_tab_check_complete(url, cached[1])
        else:
            cookie_opts = dict(self.options_panel.cookie_ydl_options())
            if self.options_panel.proxy():
                cookie_opts["proxy"] = self.options_panel.proxy()     # link checks go through the proxy too
            run_in_background(
                check_link_auto, url, cookie_opts,
                on_done=lambda result, u=url, t=tab: self._on_tab_check_complete(u, result, t),
                on_error=lambda err, u=url, t=tab: self._on_tab_check_complete(u, {"valid": False, "error": err}, t),
            )

    def _reorder_cards(self, urls: list) -> None:
        """Inserts each URL's card at its URL-box index, which Qt
        interprets as "move the widget" when the card is already in the
        layout. Result: card order always matches URL-box order."""
        for index, url in enumerate(urls):
            card = self._link_cards.get(url)
            if card is not None:
                self._link_cards_layout.insertWidget(index, card)

    def _remove_video_tab(self, url: str) -> None:
        tab = self.video_tabs.pop(url, None)
        if tab is not None:
            if tab.check_result is None:
                self._checking_count = max(0, self._checking_count - 1)
            tab.deleteLater()
        card = self._link_cards.pop(url, None)
        if card is not None:
            self._link_cards_layout.removeWidget(card)
            card.deleteLater()
        if self._selected_url == url:
            self._selected_url = None
        # Item 5: clear any per-URL banner that was showing for this
        # link. Without this, removing a link that produced a filter
        # warning leaves a stale banner claiming a filter is
        # unsatisfied for a link that's no longer in the box.
        self._dismiss_banner(f"filter_mismatch_{url}")
        # N1: the size-cap banners are per link too.
        self._dismiss_banner(f"size_cap_unavailable_{url}")
        self._dismiss_banner(f"size_cap_partial_{url}")
        self._forget_failed_check(url)
        self._sync_file_mode()
        self._update_add_all_button()

    def _forget_failed_check(self, url: str) -> None:
        """Drop `url` from the network-failure list and keep its banner true."""
        if url not in self._failed_check_urls:
            return
        self._failed_check_urls.discard(url)
        if not self._failed_check_urls:
            self._dismiss_banner("check_failed")
        elif "check_failed" in self._banners:
            self._banners["check_failed"].set_message(
                tr(
                    "{count} link check(s) failed due to a network problem.",
                    "MainWindow",
                ).format(count=len(self._failed_check_urls)),
                "error",
            )

    def _selected_tab(self) -> Optional[VideoTabWidget]:
        if self._selected_url is None:
            return None
        return self.video_tabs.get(self._selected_url)

    def _on_card_clicked(self, url: str) -> None:
        self._selected_url = url
        self._on_selection_changed()

    def _on_card_change_format(self, url: str) -> None:
        self._selected_url = url
        self._on_selection_changed()
        self._open_format_dialog()

    def _on_card_more_info(self, url: str) -> None:
        """Open the read-only Link Info dialog for this URL. Reads the
        live check_result off the tab so the dialog reflects whatever
        the latest check returned, not a stale snapshot from when the
        card was built."""
        tab = self.video_tabs.get(url)
        if tab is None or not tab.check_result:
            return
        from panels import LinkInfoDialog
        LinkInfoDialog(url, tab.check_result, self).exec()

    def _on_selection_changed(self) -> None:
        for url, card in self._link_cards.items():
            card.set_selected(url == self._selected_url)
        self._refresh_format_summary()
        if hasattr(self, "apply_to_all_btn"):
            self.apply_to_all_btn.setVisible(len(self._link_cards) > 1)
            tab = self._selected_tab()
            self.apply_to_all_btn.setEnabled(
                len(self._link_cards) > 1
                and bool(tab and tab.check_result and tab.check_result.get("valid"))
            )
        # Item 50: "Default for site" appears when a card is selected -
        # it needs a specific host to apply to, so it has no meaning in
        # the empty state.
        if hasattr(self, "set_site_default_btn"):
            self.set_site_default_btn.setVisible(self._selected_url is not None)
        self._enforce_file_mode_visibility()

    # ------------------------------------------------------------------
    # File mode: every link is a plain file (zip, iso, installer...)
    # ------------------------------------------------------------------

    def _links_are_all_files(self) -> Optional[bool]:
        """True when every checked link is a plain file, False when any is media (or there are none),
        None while a check is still running (so the window keeps whatever mode it is in)."""
        tabs = list(self.video_tabs.values())
        if not tabs:
            return False
        if any(tab.check_result is None for tab in tabs):
            return None
        valid = [tab.check_result for tab in tabs if tab.check_result.get("valid")]
        return bool(valid) and all(result.get("direct") for result in valid)

    def _sync_file_mode(self) -> None:
        wanted = self._links_are_all_files()
        if wanted is None or wanted == getattr(self, "_file_mode", False):
            self._enforce_file_mode_visibility()
            return
        self._file_mode = wanted
        self.options_panel.set_file_only(wanted)
        if not wanted:
            for widget in (self._download_as_label, self.media_type_combo):
                widget.setVisible(True)
            self._apply_ui_level(self.settings.get("ui_level"))
            self._on_selection_changed()
        else:
            self._enforce_file_mode_visibility()
        self._refresh_format_summary()

    def _enforce_file_mode_visibility(self) -> None:
        if not getattr(self, "_file_mode", False):
            return
        for widget in getattr(self, "_media_only_widgets", []):
            widget.setVisible(False)
        self._format_summary_label.setVisible(True)

    def _file_summary(self, result: dict) -> str:
        from core.utils import FILE_KIND_LABELS
        label = tr(FILE_KIND_LABELS.get(str(result.get("file_kind") or "other"), "File"), "MainWindow")
        size = result.get("size_bytes")
        return f"{label} · {format_size(size)}" if size else label

    # ------------------------------------------------------------------
    # Thumbnails (Phase 3)
    # ------------------------------------------------------------------

    def _maybe_fetch_thumbnail(self, url: str, info: dict) -> None:
        thumbnail_url = (info or {}).get("thumbnail")
        if not thumbnail_url:
            return
        # Already rendered (a re-check of the same URL) - re-apply and return.
        if url in self._thumbnail_cache:
            card = self._link_cards.get(url)
            if card is not None:
                card.set_thumbnail(self._thumbnail_cache[url])
            return
        # Already in flight - the eventual _on_thumbnail_ready will
        # update every card for this URL.
        if url in self._thumbnail_pending:
            return
        self._thumbnail_pending.add(url)
        proxy = self.options_panel.proxy()   # read on the GUI thread
        run_in_background(
            self._fetch_thumbnail_bytes, thumbnail_url, proxy,
            on_done=lambda data, u=url, ep=self._thumbnail_epoch: self._on_thumbnail_ready(u, data, ep),
        )

    _ENTRY_THUMB_JOBS = 4

    @staticmethod
    def _entry_thumbnail_url(entry: dict) -> str:
        """The picture address for one playlist entry: its own field, else the largest listed, else YouTube's by id."""
        entry = entry or {}
        url = entry.get("thumbnail")
        if not url:
            listed = [t for t in (entry.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
            if listed:
                url = listed[-1]["url"]
        if not url and entry.get("id") and "youtube" in str(entry.get("ie_key") or entry.get("extractor_key") or "").lower():
            url = f"https://i.ytimg.com/vi/{entry['id']}/mqdefault.jpg"
        return str(url or "")

    def _request_entry_thumbnail(self, video_url: str, entry: dict) -> None:
        """Playlist items are queued without ever being checked one by one, so their cards had no picture. Fetch a few
        at a time instead of one thread per entry."""
        thumb = self._entry_thumbnail_url(entry)
        if not thumb or video_url in self._thumbnail_cache or video_url in self._thumbnail_pending:
            return
        self.__dict__.setdefault("_entry_thumb_waiting", []).append((video_url, thumb))
        self._pump_entry_thumbnails()

    def _pump_entry_thumbnails(self) -> None:
        waiting = self.__dict__.setdefault("_entry_thumb_waiting", [])
        while waiting and self.__dict__.get("_entry_thumb_active", 0) < self._ENTRY_THUMB_JOBS:
            video_url, thumb = waiting.pop(0)
            if video_url in self._thumbnail_cache or video_url in self._thumbnail_pending:
                continue
            self._entry_thumb_active = self.__dict__.get("_entry_thumb_active", 0) + 1
            self._thumbnail_pending.add(video_url)
            proxy = self.options_panel.proxy()

            def done(data, u=video_url, ep=self._thumbnail_epoch):
                self._entry_thumb_active = max(0, self._entry_thumb_active - 1)
                self._on_thumbnail_ready(u, data, ep)
                self._pump_entry_thumbnails()

            run_in_background(self._fetch_thumbnail_bytes, thumb, proxy, on_done=done,
                              on_error=lambda _e, u=video_url: done(None, u))

    def _on_thumbnail_ready(self, url: str, data, epoch: Optional[int] = None) -> None:
        if epoch is not None and epoch != self._thumbnail_epoch:
            return
        self._thumbnail_pending.discard(url)
        if not data:
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(data):
            return
        # The cached pixmap is just the raw raster from the network -
        # no DPR tag here. The previous code set the pixmap's DPR from
        # the primary screen, which is what made the card render at
        # half size: the card scales to a *physical* target and reads
        # back physical .width()/.height(), but Qt's QPainter draws a
        # pixmap at its *logical* size (physical / DPR). The mismatch
        # put an 80x45 image in the top-left of a 160x90 slot on any
        # 2x display. DPR handling now lives entirely in the card,
        # which is the only thing that knows the target size and the
        # display it will actually be shown on.
        self._thumbnail_cache[url] = pixmap
        card = self._link_cards.get(url)
        if card is not None:
            card.set_thumbnail(pixmap)
        # Phase 4: if any queue card is using this URL, give it the image
        # too, so a video that finished checking after it was queued
        # still gets its thumbnail.
        queue_widget = getattr(self, "queue_widget", None)
        if queue_widget is not None:
            queue_widget.apply_thumbnail(url, pixmap)

    def _fetch_thumbnail_bytes(self, thumb_url: str,
                               proxy: str = "") -> Optional[bytes]:
        """Downloads a thumbnail image on a worker thread. Returns None
        on any failure (the card's placeholder then just stays in place
        - a missing thumbnail is never worth surfacing as an error).

        `proxy` is the string captured on the GUI thread by
        `_maybe_fetch_thumbnail`. This method must not read any Qt
        widget itself - it runs on a worker thread.

        Two defensive measures that used to be missing:

          * The URL must have an http/https scheme. Thumbnail URLs come
            from extractor metadata, which is attacker-influenced - a
            malicious playlist can supply any string in a "thumbnail"
            field. Passing a file:// URL to urlopen reads a local file
            and hands the bytes back to the caller, which then tries
            to decode them as a QPixmap. That's a file-disclosure
            primitive for whatever an extractor wanted to read, so the
            scheme is checked before the request goes out.

          * The request goes through the user's configured proxy when
            one is set. Before this, the thumbnail fetch silently
            bypassed the proxy entirely - the panel proxy was passed to
            yt-dlp for the download itself, but the thumbnail preview
            that fires before the download connected directly, telling
            every CDN the extractor named the user's real IP. The same
            is true of the redirect-preview path; see utils.
            expand_url_redirect."""
        from core.utils import _is_http_url, build_proxy_opener

        if not _is_http_url(thumb_url):
            return None
        import urllib.request
        try:
            request = urllib.request.Request(
                thumb_url, headers={"User-Agent": "Mozilla/5.0"},
            )
            opener = build_proxy_opener(proxy)
            with opener.open(request, timeout=8) as response:
                data = response.read(_MAX_THUMBNAIL_BYTES)
                return data or None
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------
    # Card lifecycle / status
    # ------------------------------------------------------------------

    def _refresh_card_for_url(self, url: str) -> None:
        """Re-renders a single card from the current state of its tab.
        Called after every check completion - a full rebuild would lose
        card selection and re-request thumbnails for every URL."""
        card = self._link_cards.get(url)
        tab = self.video_tabs.get(url)
        if card is None or tab is None:
            return
        if tab.check_result is None:
            card.set_checking()
            return
        if not tab.check_result.get("valid"):
            # Augment the raw yt-dlp error with a site-support hint
            # for the categories users can act on. The card's
            # meta_label wraps, so a two-paragraph error reads fine;
            # the hint is what turns "Unsupported URL" into "here's
            # why and here's where to check". Copy into a new dict
            # rather than mutating tab.check_result - other views
            # (LinkInfoDialog, FormatDialog) read the raw error for
            # their own display, and shouldn't show the augmented
            # text.
            result_for_card = dict(tab.check_result)
            raw_error = result_for_card.get("error", "")
            hint = site_support_hint(url, raw_error)
            if hint and raw_error:
                result_for_card["error"] = f"{raw_error}\n\n{hint}"
            card.set_result(result_for_card)
            return
        if tab.check_result.get("direct"):
            card.set_result(tab.check_result, self._file_summary(tab.check_result))
            return
        summary = format_summary_text(tab, self.options_panel)
        # PART 2: pre-download warnings surfaced on the card so a user
        # sees the problem before enqueueing. The current set is
        # (a) missing FFmpeg for a step the current options will need,
        # (b) the source is region-blocked per extractor metadata
        # (best-effort — most extractors don't expose this reliably),
        # (c) the link reports a live stream, which finalises only
        # after the stream ends.
        warnings: list = []
        from core.utils import find_ffmpeg
        if find_ffmpeg() is None and self._selection_needs_ffmpeg():
            warnings.append(tr("Missing FFmpeg — merge / embed steps will fail", "MainWindow"))
        live_status = str((tab.check_result.get("info") or {}).get("live_status") or "").lower()
        if live_status == "is_live":
            warnings.append(tr("Live stream — download completes only when the stream ends", "MainWindow"))
        card.set_result(tab.check_result, summary, warnings=warnings)
        info = tab.check_result.get("info") or {}
        self._maybe_fetch_thumbnail(url, info)

    def _check_user_constraints_after_check(self, url: str, result: dict) -> None:
        """Item 1 + item 5: after a link check finishes, warn the user
        if their current options can't be satisfied for this link.

        - Item 1: user has set a "max size (MB)" cap. If no format fits,
          show a warning banner. If some formats have unknown size, show
          an info banner noting that the cap may not be fully enforced.
        - Item 5: user has narrowed FPS/vcodec/acodec. If the filter
          matches nothing, log a warning so the user knows before they
          queue the download (yt-dlp would otherwise fall back silently).

        Only runs for single-video links; playlists are handled per-entry
        at enqueue time (the first-video sample in check_link_status
        isn't necessarily representative).
        """
        if not result.get("valid") or result.get("is_playlist"):
            return

        # Item 1: size cap.
        cap_mb = self.options_panel.max_size_mb()
        if cap_mb > 0:
            from core.utils import pick_format_under_size
            pick = pick_format_under_size(
                result.get("formats", []), cap_mb * 1024 * 1024,
            )
            if not pick["format_id"]:
                self._show_banner(
                    f"size_cap_unavailable_{url}", "warning",
                    tr(
                        "The size cap ({mb} MB) can't be met by any "
                        "format this video offers. The download will "
                        "exceed it.", "MainWindow",
                    ).format(mb=cap_mb),
                )
            elif not pick["cap_enforced"]:
                self._show_banner(
                    f"size_cap_partial_{url}", "info",
                    tr(
                        "Some formats don't report their size; the "
                        "{mb} MB cap may not be fully enforced.",
                        "MainWindow",
                    ).format(mb=cap_mb),
                )
            else:
                self._dismiss_banner(f"size_cap_unavailable_{url}")
                self._dismiss_banner(f"size_cap_partial_{url}")

        # Item 5: filter mismatch. Only meaningful in simple mode (in
        # advanced mode the user picks an exact format_id so the filters
        # don't apply).
        if self.options_panel.advanced_formats():
            return
        tab = self.video_tabs.get(url)
        if tab is None or not tab.has_friendly_filters():
            return
        fps, vcodec, acodec = tab.friendly_filters()
        formats = result.get("formats", [])
        from core.utils import (
            available_fps_values, available_vcodec_labels, available_acodec_labels,
        )
        # Each check produces a short user-facing label for the banner.
        # Unlike the previous log-only version, a mismatch now surfaces
        # in the same banner host that the size-cap warning uses, so a
        # user who never opens the Developer console still sees it.
        mismatches = []
        if fps and fps not in available_fps_values(formats):
            mismatches.append(tr("{fps} FPS", "MainWindow").format(fps=fps))
        if vcodec and vcodec not in available_vcodec_labels(formats):
            mismatches.append(tr("{codec} codec", "MainWindow").format(codec=vcodec))
        if acodec and acodec not in available_acodec_labels(formats):
            mismatches.append(
                tr("{codec} audio codec", "MainWindow").format(codec=acodec)
            )
        banner_id = f"filter_mismatch_{url}"
        if mismatches:
            # Dismiss-first so a re-check on a different URL gets a
            # fresh banner with the new per-URL action closure -
            # Banner.set_message only updates the text, not the action.
            self._dismiss_banner(banner_id)
            self._show_banner(
                banner_id, "warning",
                tr(
                    "The filter(s) {filters} match no format this link "
                    "offers. yt-dlp will fall back to the best available "
                    "format instead.",
                    "MainWindow",
                ).format(filters=", ".join(mismatches)),
                tr("Reset to Any", "MainWindow"),
                lambda u=url: self._reset_tab_filters(u),
            )
            self.log(
                f"Filter mismatch for {url}: {', '.join(mismatches)}"
            )
        else:
            self._dismiss_banner(banner_id)
