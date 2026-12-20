"""EnqueueMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QMessageBox,
)

from core.base import (
    MAX_PLAYLIST_ENTRIES_TO_QUEUE,
    tr,
)
from core.downloads.queue_manager import DownloadJob, build_direct_job, build_metalink_jobs, site_folder
from core.net.metalink import MetalinkError, is_metalink_url
from core.utils import (
    check_folder_writable,
    estimate_playlist_total_size,
    resolve_entry_url,
    resolve_outtmpl_for_entry,
    resolve_playlist_folder,
)
from ui.pages.panels import PlaylistPicker, VideoTabWidget


class EnqueueController:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    def __init__(self, window):
        self._w = window

    def _open_site_grabber(self, start_url: str = "") -> None:
        """List the files a web page links to; the ticked ones go into the link box like pasted links."""
        from core.utils import parse_custom_headers
        from ui.dialogs.grabber import SiteGrabberDialog

        panel = self._w.options_panel
        headers = {}
        if panel.user_agent():
            headers["User-Agent"] = panel.user_agent()
        if panel.referer():
            headers["Referer"] = panel.referer()
        headers.update(
            {
                k: v
                for k, v in parse_custom_headers(panel.custom_headers()).items()
                if k.lower() not in ("cookie", "authorization")
            }
        )
        if not start_url:
            existing = self._w._extract_url_candidates(self._w.url_text.toPlainText())
            start_url = existing[0] if len(existing) == 1 else ""
        dialog = SiteGrabberDialog(start_url, {"proxy": panel.proxy(), "http_headers": headers}, self._w)
        try:
            if dialog.exec() and dialog.selected_urls():
                current = self._w.url_text.toPlainText().rstrip()
                added = "\n".join(dialog.selected_urls())
                self._w.url_text.setPlainText((current + "\n" if current else "") + added)
                self._w.log(f"Site grabber: added {len(dialog.selected_urls())} link(s) from {dialog.url_edit.text()}")
        finally:
            dialog.deleteLater()

    def _send_torrent_links(self) -> None:
        """Open the Add torrents dialog with the pasted magnet / .torrent links; remove them from the box once added."""
        from core.downloads import torrent as torrent_core

        text = self._w.url_text.toPlainText()
        links = torrent_core.torrent_links_from_text(text)
        if not links:
            return
        dialog_accepted = self._w.torrents_page.add_dialog(links)
        if dialog_accepted:
            kept = [line for line in text.splitlines() if not any(link in line for link in links)]
            self._w.url_text.setPlainText("\n".join(kept))
            self._w._show_page("torrents")

    def _batch_tabs(self) -> list:
        """The (link, tab) pairs a run works on: the whole batch, or only the chosen links."""
        only = getattr(self._w, "_only_urls", None)
        return [(u, t) for u, t in list(self._w.video_tabs.items()) if only is None or u in only]

    def _download_urls(self, urls: set) -> None:
        """Queue just these links with the page's current options; the others stay where they are."""
        urls = {u for u in urls if u in self._w.video_tabs}
        if not urls:
            return
        self._w._only_urls = urls
        try:
            self._w._add_all_to_queue()
        finally:
            self._w._only_urls = None

    def _quick_download(self, url: str) -> None:
        self._download_urls({url})

    def _selected_urls(self) -> set:
        chosen = set()
        for url, tab in self._w.video_tabs.items():
            card = self._w._link_cards.get(url)
            if tab.check_result and tab.check_result.get("valid") and card is not None and card.select_box.isChecked():
                chosen.add(url)
        return chosen

    def _download_selected(self) -> None:
        self._download_urls(self._selected_urls())

    def _refresh_selection_button(self) -> None:
        """ "Download selected (N)" shows when a batch has several checked links and not all are ticked."""
        button = getattr(self._w, "add_selected_btn", None)
        if button is None:
            return
        valid = [u for u, t in self._w.video_tabs.items() if t.check_result and t.check_result.get("valid")]
        chosen = len(self._selected_urls())
        button.setVisible(len(valid) >= 2)
        button.setEnabled(0 < chosen < len(valid) or (chosen == len(valid) and chosen > 0))
        button.setText(tr("Download selected ({n})", "MainWindow").format(n=chosen))

    def _add_all_to_queue(self) -> None:
        # Reset the per-batch "skip embed" flag BEFORE anything can
        # early-return. _check_thumbnail_embed_compatibility (called a
        # few lines below) sets this flag again when the user - or a
        # saved preference - asks for the embed to be skipped. Doing
        # the reset here, rather than at the end of the method,
        # guarantees that a cancelled or failed previous run can't leak
        # the flag into this one. The early returns below are: no
        # links, still checking, cancelled compatibility prompt,
        # unwritable folder, cancelled playlist dialog, declined large-
        # playlist confirmation - every one of them used to skip the
        # trailing reset and leave the flag True, which silently
        # stripped EmbedThumbnail from the *next* batch's options even
        # when the user had picked "switch to MKV".
        self._w._skip_embed_this_batch = False
        # L22: reset the sticky duplicate choice at the start of each
        # bulk operation. A "Skip all" from a previous playlist must not
        # silently suppress every duplicate in this new one.
        self._w._bulk_duplicate_choice = None

        if not self._w.video_tabs and self._w._torrent_links_btn.isVisible():
            self._w._send_torrent_links()  # the box holds only torrent links: send them where they belong
            return
        if not self._w.video_tabs:
            # A notice, not a dialog: nothing is lost by it, and the box the person needs is right here.
            self._w._toast(tr("Paste at least one link first.", "MainWindow"), "warning")
            self._w.url_text.setFocus()
            return
        if self._w._checking_count > 0 and getattr(self._w, "_only_urls", None) is None:
            self._w._toast(tr("Some links are still being checked - try again in a moment.", "MainWindow"), "info")
            return
        # NEW: ask about the WebM-thumbnail conflict before doing any
        # of the enqueue work. Returns False if the user cancels; may
        # set self._w._skip_embed_this_batch if they choose "skip embed";
        # may change the container choice if they choose "switch to
        # MKV"; may save a persistent preference if they tick
        # "remember my choice".
        if not self._w._check_thumbnail_embed_compatibility():
            return

        # Item 2: catch silent format substitutions *before* the
        # download runs. If a link's exact requested format is no
        # longer offered by the source, offer the closest available
        # format here rather than silently downloading something
        # different (or, worse, letting yt-dlp fall back to "best").
        if not self._w._check_format_fallbacks():
            return

        # B1: same pre-enqueue prompt, but for the Simple-mode filters.
        # Exact-format-id and filter-based selectors are orthogonal
        # (the id lives in `preset_format_selector`, the filters live
        # in the friendly combos), but running them back to back in
        # one pass keeps the "pause and ask" UX consistent - the user
        # fixes one thing, then the next, without ever reaching the
        # queue in an untested-options state.
        if not self._w._check_filter_fallbacks():
            return

        # Item 1: pre-download FFmpeg check. Merging, remuxing, audio
        # conversion, subtitle embedding, chapter splitting and
        # SponsorBlock all require FFmpeg. If the current selection
        # needs it and the binary isn't available, warn once before
        # any item is queued so the user doesn't discover the problem
        # from a Failed row after a full round-trip to the extractor.
        # Cheap check - the search is memoised in utils._find_binary.
        from core.utils import find_ffmpeg

        if find_ffmpeg() is None and self._w._selection_needs_ffmpeg():
            reply = QMessageBox.warning(
                self._w,
                tr("FFmpeg is required", "MainWindow"),
                tr(
                    "The current download options need FFmpeg "
                    "(merging audio+video, remuxing, converting, or "
                    "embedding), but no FFmpeg binary was found.\n\n"
                    "The download will likely fail. Install FFmpeg "
                    "(see the Diagnostics Center) or change the "
                    "options to avoid the FFmpeg-requiring step.\n\n"
                    "Continue anyway?",
                    "MainWindow",
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        # Item 20: burn-in falls back to embed when it can't be done
        # cleanly. build_media_options has already decided the actual
        # PP, but there's no log handle there - announce the fallback
        # here where the user will see it.
        if (
            self._w.options_panel.download_subs()
            and self._w.options_panel.subtitle_delivery_mode() == "burn_in"
            and self._w.options_panel.media_type() == "video"
        ):
            _langs = self._w.options_panel.sub_langs()
            if len(_langs) != 1:
                self._w.log(
                    f"Burn-in requires exactly one subtitle language; "
                    f"{len(_langs)} selected. Falling back to embed for "
                    "this batch."
                )

        # M14: validate the clip range before doing any enqueue work.
        # An invalid clip time used to be silently coerced to 0.0 (or
        # to "no clip at all"), which meant a typo downloaded the
        # whole video. Fail loud instead, and point at the field
        # that needs fixing.
        if self._w.options_panel.clip_enabled():
            from core.utils import validate_clip

            ok, error = validate_clip(
                self._w.options_panel.clip_start(),
                self._w.options_panel.clip_end(),
            )
            if not ok:
                self._add_problem(
                    tr(
                        "The clip time range is invalid: {error}. Fix the clip fields in Advanced options, "
                        'or uncheck "Clip a time range only".',
                        "MainWindow",
                    ).format(error=error)
                )
                return

        self._w._remove_banner("add_problem")
        base_folder = Path(self._w.folder_edit.text())

        try:
            base_folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._add_problem(tr("Can't use that folder: {err}", "MainWindow").format(err=e))
            return

        is_private = self._w.private_mode_check.isChecked()
        if is_private:
            from core.utils import resolve_private_folder

            base_folder = resolve_private_folder(base_folder)

        writable_ok, writable_detail = check_folder_writable(str(base_folder))
        if not writable_ok:
            self._add_problem(writable_detail)
            return

        self._w._pending_playlist_choices = {}
        if not self._w._choose_playlist_downloads():
            return
        if not self._w._confirm_playlist_dry_run(base_folder):
            return
        if not self._w._confirm_enough_space(base_folder):
            return

        added = 0
        skipped_invalid = 0
        skipped_duplicate = 0
        skipped_by_rules = 0

        # A package name puts this whole batch in its own folder and one queue group.
        from core.downloads.packages import clean_package_name

        package_name = clean_package_name(self._w.package_edit.text()) if hasattr(self._w, "package_edit") else ""
        self._w._active_package = None
        if package_name:
            self._w._active_package = {
                "name": package_name,
                "group_id": self._w.queue_manager.new_group_id(),
            }
            try:
                self._w._effective_base_folder(is_private).mkdir(parents=True, exist_ok=True)
            except OSError as e:
                self._w._active_package = None
                box = QMessageBox(
                    QMessageBox.Critical,
                    tr("Invalid folder", "MainWindow"),
                    tr("Can't use that folder:\n{err}", "MainWindow").format(err=e),
                    parent=self._w,
                )
                box.setTextFormat(Qt.PlainText)  # the error text comes from the operating system
                box.exec()
                return
        try:
            added, skipped_invalid, skipped_duplicate, skipped_by_rules = self._w._enqueue_batch(
                is_private, added, skipped_invalid, skipped_duplicate, skipped_by_rules
            )
        finally:
            self._w._active_package = None
        if added and package_name and hasattr(self._w, "package_edit"):
            self._w.package_edit.clear()
        self._w._finish_add_all(added, skipped_invalid, skipped_duplicate, skipped_by_rules)

    def _add_problem(self, message: str) -> None:
        """Show why nothing was queued as a banner on the Add page (no modal) and point at the folder field."""
        self._w._show_banner("add_problem", "error", message)
        edit = getattr(self._w, "folder_edit", None)
        if edit is not None:
            edit.setFocus()

    def _enqueue_batch(self, is_private, added, skipped_invalid, skipped_duplicate, skipped_by_rules):
        for url, tab in self._w._batch_tabs():
            if not self._w._url_allowed(url):
                skipped_by_rules += 1
                continue
            result = tab.check_result
            if not result or not result.get("valid"):
                skipped_invalid += 1
                continue

            if result.get("direct") and is_metalink_url(url):
                # A Metalink expands into one download per file it lists, each with its mirrors and checksum.
                try:
                    with self._w._site_profile_applied(url, tab):
                        file_folder = self._w._effective_base_folder(is_private)
                        jobs = build_metalink_jobs(
                            self._w.options_panel,
                            file_folder,
                            self._w.options_panel.retry_policy(),
                            url,
                            result.get("website", "Direct"),
                        )
                except MetalinkError:
                    skipped_invalid += 1
                    continue
                for job in jobs:
                    self._w._tag_package(job)
                    job.enqueue_with(self._w.queue_manager)
                    added += 1
                continue

            if result.get("direct"):
                # A plain file: no format, subtitle or playlist choices, so it goes straight to the direct engine.
                with self._w._site_profile_applied(url, tab):
                    file_folder = self._w._effective_base_folder(is_private)
                    job = build_direct_job(
                        self._w.options_panel,
                        file_folder,
                        self._w.options_panel.retry_policy(),
                        url,
                        result.get("website", "Direct"),
                    )
                expected = getattr(self._w, "_expected_sha256", {}).get(url, "")
                if expected:
                    job.options["direct_sha256"] = expected
                self._w._tag_package(job)
                job.enqueue_with(self._w.queue_manager)
                added += 1
                continue

            is_playlist = result["is_playlist"]
            playlist_choice = self._w._pending_playlist_choices.get(url)
            if is_playlist and playlist_choice:
                # S4: site profiles wrap playlist enqueues too. Without
                # this, a user who set "archive MKV" as the youtube.com
                # default got archive MKV for single videos but the
                # panel's *current* format for every entry in a
                # playlist.
                with self._w._site_profile_applied(url, tab):
                    playlist_base = self._w._effective_base_folder(is_private)
                    if playlist_choice["mode"] == "video":
                        added += self._w._enqueue_selected_playlist_video(
                            tab,
                            result,
                            playlist_base,
                            private=is_private,
                            naming_template=playlist_choice.get("naming_template"),
                        )
                    elif playlist_choice["mode"] == "selected":
                        added += self._w._enqueue_selected_playlist_entries(
                            tab,
                            result,
                            playlist_base,
                            private=is_private,
                            selected_entries=playlist_choice.get("entries", []),
                            naming_template=playlist_choice.get("naming_template"),
                        )
                    else:
                        added += self._w._enqueue_playlist_group(
                            tab,
                            result,
                            playlist_base,
                            private=is_private,
                            selected_range=(playlist_choice["start"], playlist_choice["end"]),
                            naming_template=playlist_choice.get("naming_template"),
                        )
                continue
            # Item 50 / S4: apply the site default profile (if one exists
            # for this URL's host) BEFORE folder resolution, duplicate
            # checking, and option building. The profile's destination
            # ("destination" field in the profile dict, loaded into the
            # panel via apply_settings) and its duplicate-avoid setting
            # both need to be in force by the time _resolve_standalone_folder
            # and _duplicate_action run.
            #
            # The context manager restores the panel afterwards, so a
            # mixed-site batch queues each URL with its own site profile
            # without disturbing the session panel.
            with self._w._site_profile_applied(url, tab):
                category_folder = self._w._category_folder_for(result["info"])
                # Read folder_edit inside the with-block: the site
                # profile may have overridden the destination, and
                # base_folder (the pre-loop snapshot) is stale.
                effective_base = self._w._effective_base_folder(is_private)
                if not getattr(self._w, "_active_package", None):  # a named package keeps all its files together
                    effective_base = site_folder(url, effective_base)
                folder = self._w._resolve_standalone_folder(
                    effective_base,
                    result.get("website", ""),
                    category_folder=category_folder,
                )
                title = result["info"].get("title", url)
                website = result.get("website", "Unknown")
                duplicate_action = self._w._duplicate_action(
                    url,
                    result.get("video_id"),
                    title,
                    folder,
                    self._w.options_panel.current_outtmpl(),
                )
                if duplicate_action == "skip":
                    skipped_duplicate += 1
                    continue
                options, reserved_folder, reserved_title = self._w._build_download_options(
                    tab,
                    folder,
                    duplicate_action=duplicate_action,
                )
                job = DownloadJob(
                    url=url,
                    options=options,
                    title=title,
                    folder=str(folder),
                    website=website,
                    reserved_folder=reserved_folder,
                    reserved_title=reserved_title,
                    private=is_private,
                    video_id=result.get("video_id"),
                    download_settings=self._w._download_settings_snapshot(tab, folder),
                    retry_policy=self._w.options_panel.retry_policy(),
                    estimated_size_bytes=tab.estimate_size_bytes(
                        self._w.options_panel.media_type(),
                        self._w.options_panel.advanced_formats(),
                    ),
                )
            self._w._tag_package(job)
            job.enqueue_with(self._w.queue_manager)
            added += 1
        return added, skipped_invalid, skipped_duplicate, skipped_by_rules

    def _tag_package(self, job) -> None:
        """Put a job into the package being added (one queue group named after it)."""
        package = getattr(self._w, "_active_package", None)
        if package and not job.group_id:
            job.group_id, job.group_title = package["group_id"], package["name"]

    def _finish_add_all(self, added, skipped_invalid, skipped_duplicate, skipped_by_rules) -> None:
        notes = []
        if skipped_invalid:
            notes.append(f"skipped {skipped_invalid} link(s) still checking or invalid")
        if skipped_duplicate:
            notes.append(f"skipped {skipped_duplicate} already-queued video(s)")
        if skipped_by_rules:
            notes.append(f"skipped {skipped_by_rules} URL(s) blocked by host rules")
        if notes:
            self._w.log("Add to queue: " + ", ".join(notes) + ".")
        if added == 0 and not notes:
            QMessageBox.information(
                self._w,
                tr("Nothing to add", "MainWindow"),
                tr("None of the links have finished checking yet.", "MainWindow"),
            )
        elif added:
            # If the queue is held, a plain "Added N" success toast is
            # actively misleading: the user has just been told their
            # download was accepted, and it's sitting Queued because
            # pause_all is still holding the queue. Say so explicitly,
            # and use the warning level so it doesn't get lost.
            if self._w.queue_manager.queue_paused:
                self._w._toast(
                    tr(
                        "Added {count} to the queue. The queue is paused, so they will wait until you resume it.",
                        "MainWindow",
                    ).format(count=added),
                    "warning",
                )
            else:
                self._w._toast(
                    tr("Added {count} to the queue.", "MainWindow").format(count=added),
                    "success",
                )

    def _choose_playlist_downloads(self) -> bool:
        self._w._pending_playlist_choices = {}
        for url, tab in self._w._batch_tabs():
            result = tab.check_result
            if not (result and result.get("valid") and result.get("is_playlist") and result.get("entries")):
                continue
            entries = result["entries"]
            selected = result.get("selected_video_entry")
            if selected is None and result.get("selected_video_id"):
                selected = next(
                    (entry for entry in entries if str(entry.get("id")) == result["selected_video_id"]),
                    None,
                )
            selected_label = (
                selected.get("title") or selected.get("id") or resolve_entry_url(selected) if selected else ""
            )
            dialog = PlaylistPicker(
                result["info"].get("title", "Playlist"),
                len(entries),
                selected_label,
                entries,
                self._w,
                is_channel=result.get("url_type") == "channel",
                url=url,
                cookie_opts=self._w.options_panel.cookie_ydl_options(),
                proxy=self._w.options_panel.proxy(),
                known_ids=self._w._history_video_ids(),
                known_urls=self._w._history_urls(),
            )
            if not dialog.exec():
                self._w._pending_playlist_choices.clear()
                return False
            choice = dialog.choice()
            if choice["mode"] == "video":
                choice["entry"] = selected
            elif choice["mode"] == "selected":
                choice["entries"] = [entry for entry in choice.get("entries", []) if entry]
            self._w._pending_playlist_choices[url] = choice
        return True

    def _playlist_dry_run_specs(self) -> list:
        specs = []
        for tab in self._w.video_tabs.values():
            result = tab.check_result
            choice = self._w._pending_playlist_choices.get(tab.url)
            if not (
                result
                and result.get("valid")
                and result.get("is_playlist")
                and choice
                and choice["mode"] in ("all", "range", "selected")
            ):
                continue
            entries = result.get("entries") or []
            if choice["mode"] == "selected":
                selected_entries = list(choice.get("entries") or [])
                count = min(len(selected_entries), MAX_PLAYLIST_ENTRIES_TO_QUEUE)
                if count <= 0:
                    continue
                estimate = estimate_playlist_total_size(
                    result.get("formats") or [], tab.quality_combo.currentText(), count
                )
                specs.append(
                    {
                        "title": result["info"].get("title") or "Playlist",
                        "count": count,
                        "estimate": estimate,
                    }
                )
                continue
            start, end = choice["start"], choice["end"]
            if start > 1 or end < len(entries):
                entries = entries[start - 1 : end]
            count = min(len(entries), MAX_PLAYLIST_ENTRIES_TO_QUEUE)
            if count <= 0:
                continue
            estimate = estimate_playlist_total_size(result.get("formats") or [], tab.quality_combo.currentText(), count)
            specs.append(
                {
                    "title": result["info"].get("title") or "Playlist",
                    "count": count,
                    "estimate": estimate,
                }
            )
        return specs

    def _estimate_batch_bytes(self):
        """(total estimated bytes, complete?) for everything about to be
        queued: single videos from their chosen format, playlists from the
        sampled first video times the number of items."""
        total = 0
        complete = True
        for tab in self._w.video_tabs.values():
            result = tab.check_result
            if not (result and result.get("valid")) or result.get("is_playlist"):
                continue
            size = tab.estimate_size_bytes(
                self._w.options_panel.media_type(),
                self._w.options_panel.advanced_formats(),
            )
            if size:
                total += size
            else:
                complete = False
        for spec in self._w._playlist_dry_run_specs():
            if spec["estimate"]:
                total += spec["estimate"]
            else:
                complete = False
        return total, complete

    def _enqueue_playlist_group(
        self,
        tab: VideoTabWidget,
        result: dict,
        base_folder: Path,
        private: bool = False,
        selected_range: tuple | None = None,
        naming_template: str | None = None,
    ) -> int:
        entries = result.get("entries") or []
        start, end = selected_range or (1, len(entries))
        if start > 1 or end < len(entries):
            entries = entries[start - 1 : end]
            self._w.log(f"Playlist range: queuing items {start}-{end} of the playlist.")

        total_found = len(entries)
        if total_found > MAX_PLAYLIST_ENTRIES_TO_QUEUE:
            self._w.log(
                f"Playlist has {total_found} videos - only queuing the first "
                f"{MAX_PLAYLIST_ENTRIES_TO_QUEUE} to keep the queue manageable. "
                "Run Add All to Queue again later to queue more (duplicates are skipped)."
            )
            entries = entries[:MAX_PLAYLIST_ENTRIES_TO_QUEUE]

        playlist_title = result["info"].get("title") or "Playlist"
        # Item 51: category folder goes between the extractor folder
        # (when on) and the playlist title (when on), so a music
        # playlist lands in .../Music/My Album/ not .../My Album/Music/.
        playlist_category = self._w._category_folder_for(result["info"])
        playlist_folder = resolve_playlist_folder(
            base_folder,
            playlist_title,
            result.get("website", ""),
            subdirectory_extractor=self._w.options_panel.subdirectory_extractor(),
            subdirectory_playlist_title=self._w.options_panel.subdirectory_playlist_title(),
            category_folder=playlist_category,
        )
        template = naming_template or self._w.options_panel.current_outtmpl()
        group_id = self._w.queue_manager.new_group_id()

        playlist_quality_value = tab.quality_combo.currentText()
        preset_override = tab.preset_format_selector
        if self._w.options_panel.media_type() == "video" and self._w.options_panel.advanced_formats():
            info = tab.video_format_map.get(tab.quality_combo.currentText())
            height = info.get("height") if info else None
            playlist_quality_value = f"{height}p" if height else "Best"
            self._w.log(
                f"'{playlist_title}': advanced format picks are only sampled from the first "
                f"video, so playlist entries will target {playlist_quality_value} instead."
            )

        playlist_fps, playlist_vcodec, playlist_acodec = tab.friendly_filters()

        added = 0
        skipped_duplicate = 0
        skipped_unresolved = 0
        skipped_by_rules = 0
        # Item 2: reverse_order reverses the *queue order* but preserves
        # each entry's original playlist index (so %(playlist_index)03d
        # filenames still match the source's order, not the reversed
        # one). Build the (index, entry) pairs first, then flip if
        # requested.
        reverse_order = bool((self._w._pending_playlist_choices.get(tab.url) or {}).get("reverse_order"))
        indexed_entries = list(enumerate(entries, start=start))
        if reverse_order:
            indexed_entries.reverse()
        for index, entry in indexed_entries:
            video_url = resolve_entry_url(entry)
            if not video_url:
                skipped_unresolved += 1
                continue
            if not self._w._url_allowed(video_url):
                skipped_by_rules += 1
                continue
            title = entry.get("title") or "Untitled"
            entry_template = resolve_outtmpl_for_entry(template, index)
            duplicate_action = self._w._duplicate_action(
                video_url,
                str(entry.get("id") or "") or None,
                title,
                playlist_folder,
                entry_template,
            )
            if duplicate_action == "skip":
                skipped_duplicate += 1
                continue

            if duplicate_action == "overwrite":
                reserved_title = self._w.queue_manager.reserve_exact_title(playlist_folder, title)
            elif duplicate_action == "anyway" and "%(title)s" not in entry_template:
                entry_template, reserved_title = self._w.queue_manager.reserve_unique_output_template(
                    playlist_folder,
                    entry_template,
                )
            else:
                entry_template, reserved_title = self._w.queue_manager.reserve_unique_title(
                    playlist_folder,
                    entry_template,
                    title,
                    self._w.options_panel.avoid_overwrite() or duplicate_action == "anyway",
                )
            entry_template = self._w._distinct_by_video_id(entry_template, duplicate_action)
            options = self._w._build_base_options(playlist_folder, entry_template)
            if duplicate_action == "overwrite":
                options["overwrites"] = True
                options["continuedl"] = False
            options.update(
                self._w.options_panel.build_media_options(
                    playlist_quality_value,
                    audio_formats=None,
                    format_selector_override=preset_override,
                    fps=playlist_fps,
                    vcodec=playlist_vcodec,
                    acodec=playlist_acodec,
                    max_vbr=tab.video_bitrate_limit,
                )
            )
            # Match _build_download_options: a "skip embed" choice made
            # for this batch is honored on every item, playlist entries
            # included. Without this, a batch containing a playlist
            # got EmbedThumbnail on every playlist entry even though
            # the user had picked "skip embed" — which then silently
            # no-ops on the WebM sources that triggered the prompt, and
            # orphans the .webp side file next to the download.
            if getattr(self._w, "_skip_embed_this_batch", False):
                pps = options.get("postprocessors")
                if isinstance(pps, list):
                    options["postprocessors"] = [pp for pp in pps if pp.get("key") != "EmbedThumbnail"]

            job = DownloadJob(
                url=video_url,
                options=options,
                title=title,
                folder=str(playlist_folder),
                group_id=group_id,
                website=result.get("website", "Unknown"),
                reserved_folder=str(playlist_folder),
                reserved_title=reserved_title,
                group_title=playlist_title,
                private=private,
                video_id=str(entry.get("id") or "") or None,
                download_settings=self._w._download_settings_snapshot(tab, playlist_folder),
                retry_policy=self._w.options_panel.retry_policy(),
                # Same estimate for every entry: only the sample
                # video's formats are known at enqueue time. Rough,
                # but better than 0 for the queue-wide remaining
                # figure, which otherwise can't see queued items.
                estimated_size_bytes=tab.estimate_size_bytes(
                    self._w.options_panel.media_type(),
                    self._w.options_panel.advanced_formats(),
                ),
            )
            # L21: enqueue without auto-start so a batch of N items
            # doesn't call _try_start_next (O(n)) N times.
            job.enqueue_with(self._w.queue_manager, auto_start=False)
            self._w._request_entry_thumbnail(video_url, entry)
            added += 1

        # L21: single scheduler kick after the whole batch is queued.
        if added:
            self._w.queue_manager._try_start_next()

        if skipped_duplicate or skipped_unresolved or skipped_by_rules:
            self._w.log(
                f"'{playlist_title}': skipped {skipped_duplicate} already-queued and "
                f"{skipped_unresolved} unresolvable and {skipped_by_rules} blocked video(s)."
            )
        if added == 0:
            self._w.log(f"'{playlist_title}': nothing new to queue.")

        return added

    def _enqueue_selected_playlist_entries(
        self,
        tab: VideoTabWidget,
        result: dict,
        base_folder: Path,
        private: bool = False,
        selected_entries: list | None = None,
        naming_template: str | None = None,
    ) -> int:
        entries = list(selected_entries or [])
        if not entries:
            return 0
        playlist_title = result["info"].get("title") or "Playlist"
        playlist_category = self._w._category_folder_for(result["info"])
        playlist_folder = resolve_playlist_folder(
            base_folder,
            playlist_title,
            result.get("website", ""),
            subdirectory_extractor=self._w.options_panel.subdirectory_extractor(),
            subdirectory_playlist_title=self._w.options_panel.subdirectory_playlist_title(),
            category_folder=playlist_category,
        )
        template = naming_template or self._w.options_panel.current_outtmpl()
        group_id = self._w.queue_manager.new_group_id()
        playlist_quality_value = tab.quality_combo.currentText()
        preset_override = tab.preset_format_selector
        if self._w.options_panel.media_type() == "video" and self._w.options_panel.advanced_formats():
            info = tab.video_format_map.get(tab.quality_combo.currentText())
            height = info.get("height") if info else None
            playlist_quality_value = f"{height}p" if height else "Best"
        playlist_fps, playlist_vcodec, playlist_acodec = tab.friendly_filters()

        added = 0
        skipped_duplicate = 0
        skipped_unresolved = 0
        skipped_by_rules = 0
        # L21: precompute the (id -> index) map once so the per-item
        # lookup is O(1) instead of O(n) x2 (the previous code did both
        # `entry in list` and `list.index(entry)` for every entry — an
        # effective O(n²) over the playlist).
        original_entries = result.get("entries") or []
        entries_by_id = {entry.get("id"): idx for idx, entry in enumerate(original_entries, start=1) if entry.get("id")}
        # Item 2: reverse_order is honored here the same way as in
        # _enqueue_playlist_group - queue order flips, but
        # %(playlist_index) filenames use each entry's original index.
        reverse_order = bool((self._w._pending_playlist_choices.get(tab.url) or {}).get("reverse_order"))
        indexed_entries = list(enumerate(entries, start=1))
        if reverse_order:
            indexed_entries.reverse()
        for index, entry in indexed_entries:
            video_url = resolve_entry_url(entry)
            if not video_url:
                skipped_unresolved += 1
                continue
            if not self._w._url_allowed(video_url):
                skipped_by_rules += 1
                continue
            title = entry.get("title") or "Untitled"
            # O(1) lookup; fallback to the enumerate index if the entry
            # has no id or was not present in the original playlist.
            item_index = entries_by_id.get(entry.get("id"), index)
            entry_template = resolve_outtmpl_for_entry(template, item_index)
            duplicate_action = self._w._duplicate_action(
                video_url,
                str(entry.get("id") or "") or None,
                title,
                playlist_folder,
                entry_template,
            )
            if duplicate_action == "skip":
                skipped_duplicate += 1
                continue
            if duplicate_action == "overwrite":
                reserved_title = self._w.queue_manager.reserve_exact_title(playlist_folder, title)
            elif duplicate_action == "anyway" and "%(title)s" not in entry_template:
                entry_template, reserved_title = self._w.queue_manager.reserve_unique_output_template(
                    playlist_folder,
                    entry_template,
                )
            else:
                entry_template, reserved_title = self._w.queue_manager.reserve_unique_title(
                    playlist_folder,
                    entry_template,
                    title,
                    self._w.options_panel.avoid_overwrite() or duplicate_action == "anyway",
                )
            entry_template = self._w._distinct_by_video_id(entry_template, duplicate_action)
            options = self._w._build_base_options(playlist_folder, entry_template)
            if duplicate_action == "overwrite":
                options["overwrites"] = True
                options["continuedl"] = False
            options.update(
                self._w.options_panel.build_media_options(
                    playlist_quality_value,
                    audio_formats=None,
                    format_selector_override=preset_override,
                    fps=playlist_fps,
                    vcodec=playlist_vcodec,
                    acodec=playlist_acodec,
                    max_vbr=tab.video_bitrate_limit,
                )
            )
            # See _enqueue_playlist_group: honor this batch's
            # "skip embed" choice on playlist-selected entries too.
            if getattr(self._w, "_skip_embed_this_batch", False):
                pps = options.get("postprocessors")
                if isinstance(pps, list):
                    options["postprocessors"] = [pp for pp in pps if pp.get("key") != "EmbedThumbnail"]

            job = DownloadJob(
                url=video_url,
                options=options,
                title=title,
                folder=str(playlist_folder),
                group_id=group_id,
                website=result.get("website", "Unknown"),
                reserved_folder=str(playlist_folder),
                reserved_title=reserved_title,
                group_title=playlist_title,
                private=private,
                video_id=str(entry.get("id") or "") or None,
                download_settings=self._w._download_settings_snapshot(tab, playlist_folder),
                retry_policy=self._w.options_panel.retry_policy(),
                estimated_size_bytes=tab.estimate_size_bytes(
                    self._w.options_panel.media_type(),
                    self._w.options_panel.advanced_formats(),
                ),
            )
            # L21: same auto_start suppression as _enqueue_playlist_group.
            job.enqueue_with(self._w.queue_manager, auto_start=False)
            self._w._request_entry_thumbnail(video_url, entry)
            added += 1

        # L21: single scheduler kick after the whole batch is queued.
        if added:
            self._w.queue_manager._try_start_next()

        if skipped_duplicate or skipped_unresolved or skipped_by_rules:
            self._w.log(
                f"'{playlist_title}': skipped {skipped_duplicate} already-queued and "
                f"{skipped_unresolved} unresolvable and {skipped_by_rules} blocked video(s)."
            )
        if added == 0:
            self._w.log(f"'{playlist_title}': nothing new to queue.")
        return added

    def _enqueue_selected_playlist_video(
        self,
        tab: VideoTabWidget,
        result: dict,
        base_folder: Path,
        private: bool = False,
        naming_template: str | None = None,
    ) -> int:
        choice = self._w._pending_playlist_choices.get(tab.url, {})
        entry = choice.get("entry")
        video_url = resolve_entry_url(entry) if entry else None
        if not video_url:
            self._w.log("Selected playlist video could not be resolved; nothing was queued.")
            return 0
        if not self._w._url_allowed(video_url):
            self._w.log(f"Selected playlist video blocked by URL host rules: {video_url}")
            return 0
        title = entry.get("title") or video_url
        folder = self._w._resolve_standalone_folder(
            base_folder,
            result.get("website", ""),
            category_folder=self._w._category_folder_for(result.get("info") or {}),
        )
        video_id = str(entry.get("id") or "") or result.get("video_id")
        template = naming_template or self._w.options_panel.current_outtmpl()
        playlist_entries = result.get("entries") or []
        entry_index = next(
            (index for index, candidate in enumerate(playlist_entries, start=1) if candidate is entry),
            None,
        )
        if entry_index is None:
            entry_index = next(
                (
                    index
                    for index, candidate in enumerate(playlist_entries, start=1)
                    if entry.get("id") and str(candidate.get("id")) == str(entry.get("id"))
                ),
                1,
            )
        template = resolve_outtmpl_for_entry(template, entry_index)
        duplicate_action = self._w._duplicate_action(
            video_url,
            video_id,
            title,
            folder,
            template,
        )
        if duplicate_action == "skip":
            return 0
        options, reserved_folder, reserved_title = self._w._build_download_options(
            tab,
            folder,
            title,
            duplicate_action,
            outtmpl_override=template,
        )
        DownloadJob(
            url=video_url,
            options=options,
            title=title,
            folder=str(folder),
            website=result.get("website", "Unknown"),
            reserved_folder=reserved_folder,
            reserved_title=reserved_title,
            private=private,
            video_id=video_id,
            download_settings=self._w._download_settings_snapshot(tab, folder),
            retry_policy=self._w.options_panel.retry_policy(),
            estimated_size_bytes=tab.estimate_size_bytes(
                self._w.options_panel.media_type(),
                self._w.options_panel.advanced_formats(),
            ),
        ).enqueue_with(self._w.queue_manager)
        return 1
