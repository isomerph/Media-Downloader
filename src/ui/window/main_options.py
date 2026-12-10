"""OptionsMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QMessageBox,
)

from core.base import (
    tr,
)
from core.utils import (
    normalize_url,
)
from ui.dialogs.dialogs import (
    BandwidthScheduleDialog,
)
from ui.pages.panels import VideoTabWidget


class OptionsMixin:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    # ------------------------------------------------------------------
    # Building yt-dlp options for the queue
    # ------------------------------------------------------------------

    def _build_base_options(self, folder: Path, outtmpl: str) -> dict:
        from core.downloads.services import build_base_options

        retry_policy = self.options_panel.retry_policy()
        self.queue_manager.set_retry_policy(retry_policy)
        opts, aria2c_warning = build_base_options(
            self.options_panel,
            retry_policy,
            folder,
            outtmpl,
            aux_paths=self._aux_subfolder_paths(folder),
        )
        if aria2c_warning and not self._aria2c_missing_warned:
            self.log(aria2c_warning)
            self._aria2c_missing_warned = True
        return opts

    def _selection_needs_ffmpeg(self) -> bool:
        """Item 1: True when the current options will invoke an FFmpeg
        step (merge, remux, convert, embed, chapter-split, or
        SponsorBlock). Used by _add_all_to_queue's pre-download
        warning so an FFmpeg-less install warns before queueing
        rather than producing a Failed row per link.

        Deliberately permissive: returns True for any configuration
        where an FFmpeg subprocess is *likely*, because a false
        positive (warning when not strictly needed) is much cheaper
        than a false negative (silently queueing a batch that all
        fail). The user can always choose "Yes" to proceed."""
        op = self.options_panel
        if op.media_type() == "video":
            # Almost every video download from YouTube-style sites
            # merges separate video+audio streams; that's an FFmpeg
            # step. Only "Single format" (combined) downloads avoid
            # it, and we can't know the source layout before enqueue.
            return True
        if op.container() != "Auto":
            return True
        if op.audio_format() not in ("Auto",):
            return True
        if op.download_subs() or op.embed_subs():
            return True
        if op.download_thumb() and op.embed_thumb_in_file():
            return True
        if op.embed_metadata() or op.embed_chapters():
            return True
        if op.sponsorblock_enabled():
            return True
        if op.clip_enabled() or op.split_chapters():
            return True
        return False

    from contextlib import contextmanager as _cm  # noqa: E402 - local import for readability

    @_cm
    def _site_profile_applied(self, url: str, tab):
        """Item 50 / S4: temporarily apply the site profile for `url`'s host.
        ...
        """
        from core.base import site_profile_for_url

        profile = site_profile_for_url(url)
        if profile is None:
            yield
            return
        saved_panel = self.options_panel.current_settings_dict()
        saved_folder = self.folder_edit.text()
        saved_tab = None
        if tab is not None:
            saved_tab = {
                "selector": tab.preset_format_selector,
                "vbr": tab.video_bitrate_limit,
                "quality": tab.quality_combo.currentText(),
            }
        try:
            self.options_panel.apply_settings(profile.get("settings") or {})
            # Destination override: a profile that carries a
            # "destination" string overrides the session folder for
            # this one enqueue. The folder_edit is the source of
            # truth for _resolve_standalone_folder's base_folder
            # (see _add_all_to_queue, which now reads it inside the
            # with-block rather than using a pre-computed local).
            profile_destination = (profile.get("destination") or "").strip()
            if profile_destination:
                self.folder_edit.setText(profile_destination)
            if tab is not None:
                fmt = profile.get("format") or {}
                if fmt.get("selector"):
                    tab.apply_preset_format_selector(fmt["selector"])
                if fmt.get("vbr"):
                    try:
                        tab.video_bitrate_limit = int(fmt["vbr"])
                    except (TypeError, ValueError):
                        pass
                if fmt.get("quality") and tab.quality_combo.findText(fmt["quality"]) >= 0:
                    tab.quality_combo.setCurrentText(fmt["quality"])
            yield
        finally:
            self.options_panel.apply_settings(saved_panel)
            self.folder_edit.setText(saved_folder)
            if saved_tab is not None:
                tab.apply_preset_format_selector(saved_tab["selector"])
                tab.video_bitrate_limit = saved_tab["vbr"]
                if saved_tab["quality"] and tab.quality_combo.findText(saved_tab["quality"]) >= 0:
                    tab.quality_combo.setCurrentText(saved_tab["quality"])

    def _set_site_default_for_selected(self) -> None:
        """Item 50: save the current profile as the default for the
        selected link's host. Called from the "Set as site default"
        button shown when exactly one card is selected."""
        if self._selected_url is None:
            return
        from urllib.parse import urlparse

        try:
            host = (urlparse(self._selected_url).hostname or "").lower()
        except (ValueError, AttributeError):
            host = ""
        if host.startswith("www."):
            host = host[4:]
        if not host:
            return
        profile_data = self.download_preset_combo.currentData() or ""
        if not (profile_data.startswith("custom:") or profile_data.startswith("builtin:")):
            QMessageBox.information(
                self,
                tr("Set Site Default", "MainWindow"),
                tr(
                    "Select a saved or built-in profile in the Profile dropdown first, then click again.",
                    "MainWindow",
                ),
            )
            return
        # S1: keep the "builtin:" prefix intact. site_profiles._resolve_profile
        # branches on profile_id.startswith("builtin:") to look up the
        # built-in profile - stripping the prefix turned "builtin:archive"
        # into "archive", which then fell through to the user-profile
        # lookup and matched nothing. Custom (user) profiles are stored
        # by bare id, so those still need the prefix stripped.
        if profile_data.startswith("builtin:"):
            profile_id = profile_data
        else:
            profile_id = profile_data.split(":", 1)[1]
        from core.base import set_site_profile

        if set_site_profile(host, profile_id):
            self._toast(
                tr("Profile saved as default for {host}.", "MainWindow").format(host=host),
                "success",
            )
        else:
            QMessageBox.warning(
                self,
                tr("Set Site Default", "MainWindow"),
                tr("Could not save the site profile.", "MainWindow"),
            )

    def _open_site_rules_dialog(self) -> None:
        from ui.dialogs.logins import SiteRulesDialog

        SiteRulesDialog(parent=self).exec()

    def _open_site_profiles_dialog(self) -> None:
        from ui.dialogs.dialogs import SiteProfilesDialog

        SiteProfilesDialog(parent=self).exec()

    def _aux_subfolder_paths(self, folder: Path) -> dict:
        """Item 52: build the yt-dlp `paths` dict for auxiliary files.

        Reads from the checkbox widgets for the same reason
        _category_folder_for does - a change in Settings → Downloads
        must affect downloads immediately, not just after a restart.
        """
        from core.downloads.services import aux_subfolder_paths

        checks = getattr(self, "_aux_subfolder_checks", {}) or {}
        enabled = {k: v.isChecked() for k, v in checks.items()}
        return aux_subfolder_paths(
            folder,
            enabled_checks=enabled,
            settings=self.settings,
        )

    def _history_video_ids(self) -> set:
        return {
            str(entry["video_id"])
            for entry in self.history_widget.history
            if entry.get("status") == "Completed" and entry.get("video_id")
        }

    def _history_urls(self) -> set:
        return {
            normalize_url(entry["url"])
            for entry in self.history_widget.history
            if entry.get("status") == "Completed" and entry.get("url")
        }

    def _history_duplicate(self, url: str, video_id: str | None) -> dict | None:
        normalized = normalize_url(url)
        return next(
            (
                entry
                for entry in reversed(self.history_widget.history)
                if entry.get("status") == "Completed"
                and (
                    (video_id and entry.get("video_id") == video_id)
                    or (normalized and normalize_url(entry.get("url", "")) == normalized)
                )
            ),
            None,
        )

    def _duplicate_action(
        self, url: str, video_id: str | None, title: str, folder: Path, outtmpl: str, allow_overwrite: bool = True
    ) -> str:
        # L22: if the user already chose "Skip all" or "Download all
        # anyway" earlier in this batch, honour it silently.
        if self._bulk_duplicate_choice is not None:
            return self._bulk_duplicate_choice
        files = self.queue_manager.existing_files_for_title(folder, outtmpl, title)
        queued = self.queue_manager.is_already_queued(url) or self.queue_manager.queued_item_for_video_id(video_id)
        history_entry = self._history_duplicate(url, video_id)
        reserved = self.queue_manager.title_is_reserved(folder, title)
        if not (files or queued or history_entry or reserved):
            return "download"

        reasons = []
        if history_entry:
            when = str(history_entry.get("date") or "")[:10]
            try:
                from datetime import datetime as _dt

                when = _dt.strptime(when, "%Y-%m-%d").strftime("%d %b %Y").lstrip("0")
            except ValueError:
                pass
            reasons.append(
                tr("You already downloaded this on {date}.", "MainWindow").format(date=when)
                if when
                else tr("This video appears in completed download history.", "MainWindow")
            )
            self._show_notification(tr("Already downloaded", "MainWindow"), title, False)
        if queued:
            reasons.append(tr("This video is already in the queue.", "MainWindow"))
        if files:
            reasons.append(tr("A file with this output name already exists:", "MainWindow") + "\n" + str(files[0]))
            self._show_notification(tr("File already exists", "MainWindow"), files[0].name, False)
        elif reserved:
            reasons.append(tr("Another queued download has reserved this filename.", "MainWindow"))

        box = QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(tr("Possible duplicate download", "MainWindow"))
        box.setText("\n\n".join(reasons))
        skip_btn = box.addButton(tr("Skip", "MainWindow"), QMessageBox.RejectRole)
        overwrite_btn = box.addButton(tr("Overwrite", "MainWindow"), QMessageBox.DestructiveRole)
        anyway_btn = box.addButton(tr("Download Anyway", "MainWindow"), QMessageBox.AcceptRole)
        # L22: batch-scoped choices. "Skip all" and "Download all
        # anyway" both stick for the rest of this Add-to-Queue call, so
        # a 100-item playlist that's already been downloaded doesn't
        # pop 100 identical dialogs.
        skip_all_btn = box.addButton(tr("Skip All", "MainWindow"), QMessageBox.RejectRole)
        anyway_all_btn = box.addButton(
            tr("Download All Anyway", "MainWindow"),
            QMessageBox.AcceptRole,
        )
        overwrite_btn.setEnabled(bool(allow_overwrite and (files or history_entry) and not queued and not reserved))
        box.setDefaultButton(skip_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is overwrite_btn:
            return "overwrite"
        if clicked is anyway_btn:
            return "anyway"
        if clicked is skip_all_btn:
            self._bulk_duplicate_choice = "skip"
            return "skip"
        if clicked is anyway_all_btn:
            self._bulk_duplicate_choice = "anyway"
            return "anyway"
        return "skip"

    def _download_settings_snapshot(self, tab: VideoTabWidget, folder: Path) -> dict:
        """Snapshot of the options panel for this download. Persisted to
        the queue-state file and to every history entry, so the panel
        dict is scrubbed of credential-bearing fields before it leaves
        this method. See persistence._scrub_download_settings.

        Scrub here (at the source) rather than only at the persistence
        boundary, so the in-memory snapshot agrees with what ends up on
        disk: any future code that inspects item["download_settings"]
        sees the same scrubbed shape the file has, and there's exactly
        one place to reason about what's in it."""
        from core.downloads.services import download_settings_snapshot

        fps, vcodec, acodec = tab.friendly_filters()
        return download_settings_snapshot(
            panel=self.options_panel.current_settings_dict(),
            quick_preset=self.options_panel.quality_preset_combo.currentText(),
            folder=folder,
            quality=tab.quality_combo.currentText(),
            selector=tab.preset_format_selector,
            vbr=tab.video_bitrate_limit,
            fps=fps,
            vcodec=vcodec,
            acodec=acodec,
        )

    @staticmethod
    def _distinct_by_video_id(outtmpl: str, duplicate_action: str) -> str:
        """A video chosen with "Download Anyway" shares its title with a file already on disk. Numbering alone left
        the media file and its picture sharing names with the earlier download in some cases, and yt-dlp reuses a
        picture that is already there, so the new file got the old video's cover. The id makes every name unique."""
        if duplicate_action == "anyway" and "%(id)s" not in outtmpl and outtmpl.endswith(".%(ext)s"):
            return outtmpl[: -len(".%(ext)s")] + " [%(id)s].%(ext)s"
        return outtmpl

    def _build_download_options(
        self,
        tab: VideoTabWidget,
        folder: Path,
        title_override: str | None = None,
        duplicate_action: str = "download",
        outtmpl_override: str | None = None,
    ):
        title = title_override or (tab.check_result["info"].get("title", "") if tab.check_result else "")
        base_outtmpl = outtmpl_override or self.options_panel.current_outtmpl()
        if duplicate_action == "overwrite":
            outtmpl = base_outtmpl
            reserved_title = self.queue_manager.reserve_exact_title(folder, title)
        elif duplicate_action == "anyway" and "%(title)s" not in base_outtmpl:
            outtmpl, reserved_title = self.queue_manager.reserve_unique_output_template(folder, base_outtmpl)
        else:
            outtmpl, reserved_title = self.queue_manager.reserve_unique_title(
                folder,
                base_outtmpl,
                title,
                self.options_panel.avoid_overwrite() or duplicate_action == "anyway",
            )
        outtmpl = self._distinct_by_video_id(outtmpl, duplicate_action)
        options = self._build_base_options(folder, outtmpl)
        if duplicate_action == "overwrite":
            options["overwrites"] = True
            options["continuedl"] = False
        result = tab.check_result
        media_type = self.options_panel.media_type()
        audio_formats = result["audio_formats"] if media_type == "audio" else None
        audio_format_id = tab.audio_format_map.get(tab.quality_combo.currentText()) if audio_formats else None
        video_format_info = None
        if media_type == "video" and self.options_panel.advanced_formats():
            video_format_info = tab.video_format_map.get(tab.quality_combo.currentText())
        fps, vcodec, acodec = tab.friendly_filters()
        options.update(
            self.options_panel.build_media_options(
                tab.quality_combo.currentText(),
                audio_formats,
                audio_format_id,
                video_format_info,
                format_selector_override=tab.preset_format_selector,
                fps=fps,
                vcodec=vcodec,
                acodec=acodec,
                max_vbr=tab.video_bitrate_limit,
            )
        )
        # If the user chose "skip embed, keep current format" from the
        # compatibility prompt, strip the EmbedThumbnail postprocessor
        # here. writethumbnail stays on so the thumbnail still lands as
        # a side file - only the attachment step is removed.
        if getattr(self, "_skip_embed_this_batch", False):
            pps = options.get("postprocessors")
            if isinstance(pps, list):
                options["postprocessors"] = [pp for pp in pps if pp.get("key") != "EmbedThumbnail"]
        return options, str(folder), reserved_title

    def _effective_base_folder(self, private: bool) -> Path:
        """The download folder as it is *now* (a site profile may have just
        changed the folder box), moved into the hidden subfolder when the
        download is private."""
        base = Path(self.folder_edit.text())
        if private:
            from core.utils import resolve_private_folder

            base = resolve_private_folder(base)
        package = getattr(self, "_active_package", None)
        if package:
            from core.downloads.packages import package_folder

            base = package_folder(base, package["name"])  # the batch being added saves into its own folder
        return base

    def _resolve_standalone_folder(self, base_folder: Path, website: str, category_folder: str = "") -> Path:
        from core.downloads.services import resolve_standalone_folder

        return resolve_standalone_folder(
            base_folder,
            website,
            folder_structure=self.options_panel.folder_structure(),
            media_type=self.options_panel.media_type(),
            subdirectory_extractor=self.options_panel.subdirectory_extractor(),
            category_folder=category_folder,
            video_folder_name=self.settings.get("video_folder_name", "Videos"),
            audio_folder_name=self.settings.get("audio_folder_name", "Audio"),
        )

    def _category_folder_for(self, info: dict) -> str:
        """Item 51: resolve the category subfolder name for this info
        dict, or "" when auto-categorisation is disabled.

        Reads from the checkbox widgets, not self.settings: the
        settings dict is only harvested on close (`_current_settings_
        dict`), so a change made in Settings → Downloads would
        otherwise not affect downloads until the next app launch.
        Falls back to self.settings when the widgets don't exist yet
        (defensive - the only path that could run before _build_ui is
        a caller that enqueues programmatically, which doesn't exist).
        """
        from core.downloads.services import category_folder_for

        enabled = (
            self.categorize_enabled_check.isChecked()
            if hasattr(self, "categorize_enabled_check")
            else self.settings.get("categorize_enabled", False)
        )
        edits = (
            {k: v.text() for k, v in self._category_folder_edits.items()}
            if hasattr(self, "_category_folder_edits")
            else {}
        )
        return category_folder_for(
            info,
            enabled=enabled,
            category_folder_edits=edits,
            settings=self.settings,
        )

    def _open_save_folder(self, _unused: str = "") -> None:
        folder = Path(self.folder_edit.text())
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.critical(
                self,
                tr("Invalid folder", "MainWindow"),
                tr("Can't use that folder:\n{err}", "MainWindow").format(err=e),
            )
            return
        from core.utils import open_folder

        open_folder(str(folder))

    # ------------------------------------------------------------------
    # Phase 5 items 1-2: speed-limit provider
    # ------------------------------------------------------------------

    def _current_per_site_request_delay(self, url: str):
        """#17: per-site request-delay provider.

        Returns (min_ms, max_ms) when a per-site delay is configured
        for this URL's host, or (None, None) when the per-site dict
        has no match (the global min/max_request_interval_ms already
        applied by _build_base_options is used in that case)."""
        from core.base import per_site_request_delay

        try:
            matched, delay_ms = per_site_request_delay(
                url,
                self.settings.get("per_site_request_delay_ms", {}),
            )
        except Exception:  # noqa: BLE001
            return None, None
        if matched:
            return delay_ms, delay_ms
        return None, None

    def _current_speed_limit(self, url: str = "") -> int | None:
        """Composite speed-limit provider: per-site override first,
        then time-of-day schedule, then the manual limit."""
        # 1. Per-site override (Phase 5 item 2).
        from core.base import per_site_limit

        matched, limit = per_site_limit(
            url,
            self.settings.get("per_site_speed_limits", {}),
        )
        if matched:
            return limit
        # 2. Time-of-day schedule (Phase 5 item 1).
        from core.base import current_schedule

        matched, limit = current_schedule(
            self.settings.get("bandwidth_schedules", []),
        )
        if matched:
            return limit
        # 3. Manual limit from the queue widget's combo (fallback).
        return self.queue_widget.speed_limit_bytes()

    def _open_bandwidth_schedule_dialog(self) -> None:
        dlg = BandwidthScheduleDialog(
            self.settings.get("bandwidth_schedules", []),
            self.settings.get("per_site_speed_limits", {}),
            parent=self,
            per_site_request_delays=self.settings.get("per_site_request_delay_ms", {}),
        )
        if dlg.exec() == QDialog.Accepted:
            self.settings["bandwidth_schedules"] = dlg.result_schedules()
            self.settings["per_site_speed_limits"] = dlg.result_per_site_limits()
            self.settings["per_site_request_delay_ms"] = dlg.result_per_site_request_delay()
            self._toast(
                tr("Bandwidth settings updated.", "MainWindow"),
                "success",
            )
