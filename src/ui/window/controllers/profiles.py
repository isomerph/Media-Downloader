"""ProfilesMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""

import math
import uuid

from PySide6.QtWidgets import (
    QInputDialog,
    QMessageBox,
)

from core.base import (
    QUALITY_PRESET_MAP,
    QUALITY_PRESETS,
    load_download_profiles,
    normalize_quality_preset,
    save_download_profiles,
    tr,
)
from ui.dialogs.dialogs import (
    FormatDialog,
)
from ui.pages.panels import VideoTabWidget
from ui.window.main_update import (
    _ascii_digits,
)


class ProfilesController:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    def __init__(self, window):
        self._w = window

    def _restore_history_tab_settings(self, tab: VideoTabWidget, settings: dict) -> None:
        tab.apply_preset_format_selector(settings.get("selector") or None)
        tab.video_bitrate_limit = settings.get("video_bitrate_limit")
        for combo, key in (
            (tab.fps_combo, "fps"),
            (tab.vcodec_combo, "vcodec"),
            (tab.acodec_combo, "acodec"),
        ):
            value = settings.get(key)
            if value is not None:
                combo.setCurrentText(str(value))
        quality = settings.get("quality")
        if quality and tab.quality_combo.findText(quality) >= 0:
            tab.quality_combo.setCurrentText(quality)
        tab.update_size_estimate(
            self._w.options_panel.media_type(),
            self._w.options_panel.advanced_formats(),
        )

    def _on_media_type_choice_changed(self, _index: int) -> None:
        media_type = self._w.media_type_combo.currentData()
        self._w.options_panel.video_radio.setChecked(media_type == "video")
        self._w.options_panel.audio_radio.setChecked(media_type == "audio")
        # M24.4: a video-only format selector left over from a previous
        # preset would otherwise ride along onto newly added audio tabs
        # (harmless at the yt-dlp layer — build_media_options ignores
        # format_selector_override for audio — but visible in state and
        # reapplied if the user flips back to video, silently overriding
        # whatever quality they had since picked by hand).
        #
        # Only clear tabs whose selector matches the preset's, so an
        # explicitly-picked FormatDialog selector survives.
        if media_type == "audio" and self._w._pending_quality_preset:
            preset_selector = self._w._pending_quality_preset
            self._w._pending_quality_preset = None
            for tab in self._w.video_tabs.values():
                if tab.preset_format_selector == preset_selector:
                    tab.apply_preset_format_selector(None)

    def _on_download_preset_changed(self, _index: int) -> None:
        preset = self._w.download_preset_combo.currentData() or ""
        if preset.startswith("custom:"):
            profile_id = preset.split(":", 1)[1]
            self._w.settings["download_profile_id"] = profile_id
            self._w._apply_download_profile(profile_id)
            return
        # Item 49: built-in profiles share the apply path with user
        # profiles; the id prefix routes _apply_download_profile to
        # BUILTIN_DOWNLOAD_PROFILES.
        if preset.startswith("builtin:"):
            builtin_id = preset.split(":", 1)[1]
            self._w.settings["download_profile_id"] = ""
            self._w._apply_download_profile(f"builtin:{builtin_id}")
            return

        self._w.settings["download_profile_id"] = ""
        self._restore_pre_profile_settings()
        # M24.3: only flip the media-type combo when the *preset itself*
        # implies a type. Picking "Recommended" (data="") used to force
        # Video and silently undo a user's Audio selection; picking any
        # video preset used to do the same. If the user is on Audio and
        # wants no preset, they should stay on Audio.
        if preset == "Audio only":
            self._w.media_type_combo.setCurrentIndex(self._w.media_type_combo.findData("audio"))
        elif preset:
            self._w.media_type_combo.setCurrentIndex(self._w.media_type_combo.findData("video"))

        self._w.options_panel.quality_preset_combo.setCurrentText(preset)
        if not preset:
            self._w._pending_quality_preset = None
            for tab in self._w.video_tabs.values():
                tab.apply_preset_format_selector(None)
            self._w._refresh_all_quality_options()

    def _restore_pre_profile_settings(self) -> None:
        """Undo what the last profile changed (P09). Does nothing when no profile was applied in this session."""
        state = getattr(self._w, "_pre_profile_state", None)
        if not state:
            return
        self._w._pre_profile_state = None
        self._w.options_panel.apply_settings(state["settings"])
        self._w.folder_edit.setText(state["folder"])
        index = self._w.media_type_combo.findData(self._w.options_panel.media_type())
        if index >= 0:
            self._w.media_type_combo.setCurrentIndex(index)

    def _refresh_download_profile_combo(self) -> None:
        current = self._w.download_preset_combo.currentData() if hasattr(self._w, "download_preset_combo") else ""
        saved_id = self._w.settings.get("download_profile_id", "")
        profiles = load_download_profiles()
        # Item 49: built-in profiles (only "archive" today) are shown
        # at the top of the "custom profiles" section so users see
        # them without a separate UI. The "builtin:" prefix tells
        # _apply_download_profile where to load from.
        from core.base import BUILTIN_DOWNLOAD_PROFILES

        self._w.download_preset_combo.blockSignals(True)
        self._w.download_preset_combo.clear()
        self._w.download_preset_combo.addItem(tr("Recommended", "MainWindow"), "")
        for preset in QUALITY_PRESETS:
            self._w.download_preset_combo.addItem(preset, preset)
        for bid, bprofile in BUILTIN_DOWNLOAD_PROFILES.items():
            self._w.download_preset_combo.addItem(
                bprofile["name"],
                f"builtin:{bid}",
            )
        for profile in profiles:
            self._w.download_preset_combo.addItem(profile["name"], f"custom:{profile['id']}")
        wanted = (
            current
            if self._w.download_preset_combo.findData(current) >= 0
            else (f"custom:{saved_id}" if saved_id else "")
        )
        self._w.download_preset_combo.setCurrentIndex(max(0, self._w.download_preset_combo.findData(wanted)))
        self._w.download_preset_combo.blockSignals(False)

    def _save_download_profile(self) -> None:
        selected = self._w.download_preset_combo.currentData() or ""
        existing = next(
            (profile for profile in load_download_profiles() if f"custom:{profile['id']}" == selected),
            None,
        )
        name, ok = QInputDialog.getText(
            self._w,
            tr("Save Download Profile", "MainWindow"),
            tr("Profile name:", "MainWindow"),
            text=existing["name"] if existing else "",
        )
        name = name.strip()
        if not ok or not name:
            return

        profiles = load_download_profiles()
        same_name = next((p for p in profiles if p["name"].casefold() == name.casefold()), None)
        if same_name and (existing is None or same_name["id"] != existing["id"]):
            answer = QMessageBox.question(
                self._w,
                tr("Replace Profile", "MainWindow"),
                tr("A profile named '{name}' already exists. Replace it?", "MainWindow").format(name=name),
            )
            if answer != QMessageBox.Yes:
                return
            existing = same_name

        settings = self._w.options_panel.current_settings_dict()
        settings["folder"] = self._w.folder_edit.text()
        tab = self._w._selected_tab()
        format_intent = {
            key: ""
            for key in ("quality", "height", "bitrate", "vbr", "selector", "fps", "vcodec", "acodec", "format_id")
        }
        if tab is not None:
            format_intent["quality"] = tab.quality_combo.currentText()
            format_intent["selector"] = tab.preset_format_selector or ""
            fps, vcodec, acodec = tab.friendly_filters()
            format_intent.update({"fps": str(fps or ""), "vcodec": vcodec or "", "acodec": acodec or ""})
            if self._w.options_panel.media_type() == "video":
                video_info = tab.video_format_map.get(tab.quality_combo.currentText()) or {}
                format_intent["height"] = str(video_info.get("height") or "")
                format_intent["format_id"] = str(video_info.get("format_id") or "")
                format_intent["vbr"] = str(tab.video_bitrate_limit or "")
            else:
                format_id = tab.audio_format_map.get(tab.quality_combo.currentText())
                audio_info = next(
                    (
                        item
                        for item in (tab.check_result or {}).get("audio_formats", [])
                        if item.get("format_id") == format_id
                    ),
                    {},
                )
                format_intent["bitrate"] = str(audio_info.get("abr") or "")

        profile = {
            "id": existing["id"] if existing else uuid.uuid4().hex[:12],
            "name": name,
            "settings": settings,
            "destination": self._w.folder_edit.text(),
            "quick_preset": self._w.options_panel.quality_preset_combo.currentText(),
            "format": format_intent,
        }
        profiles = [p for p in profiles if p["id"] != profile["id"]]
        profiles.append(profile)
        if not save_download_profiles(profiles):
            QMessageBox.warning(
                self._w, tr("Save Profile", "MainWindow"), tr("Could not save the profile.", "MainWindow")
            )
            return
        self._w._refresh_download_profile_combo()
        self._w.download_preset_combo.setCurrentIndex(self._w.download_preset_combo.findData(f"custom:{profile['id']}"))

    def _manage_download_profiles(self) -> None:
        from ui.dialogs.dialogs import DownloadProfilesDialog

        DownloadProfilesDialog(self._w).exec()
        selected = self._w.download_preset_combo.currentData() or ""
        self._w._refresh_download_profile_combo()
        if selected.startswith("custom:") and self._w.download_preset_combo.findData(selected) < 0:
            self._w.download_preset_combo.setCurrentIndex(0)

    def _apply_download_profile(self, profile_id: str) -> None:
        # Item 49: accept a "builtin:<id>" prefix for shipped profiles.
        if profile_id.startswith("builtin:"):
            from core.base import BUILTIN_DOWNLOAD_PROFILES

            profile = BUILTIN_DOWNLOAD_PROFILES.get(
                profile_id.split(":", 1)[1],
            )
        else:
            profile = next(
                (p for p in load_download_profiles() if p["id"] == profile_id),
                None,
            )
        if profile is None:
            self._w._refresh_download_profile_combo()
            return

        # Map legacy preset names ("4K HDR") to their current form
        # ("4K") before using the value anywhere. Profiles saved under
        # the old name still carry it, and without this normalization
        # the combo's setCurrentText would silently no-op (the item no
        # longer exists in the combo) and QUALITY_PRESET_MAP.get would
        # return None, dropping the selector and reverting the profile
        # to "Recommended". See constants.LEGACY_QUALITY_PRESET_ALIASES.
        quick_preset = normalize_quality_preset(profile.get("quick_preset", ""))
        # P09: remember what the options and folder were before the first profile was applied, so choosing
        # "Recommended" can put them back instead of leaving the profile's values active.
        if getattr(self._w, "_pre_profile_state", None) is None:
            self._w._pre_profile_state = {
                "settings": self._w.options_panel.current_settings_dict(),
                "folder": self._w.folder_edit.text(),
            }
        self._w.options_panel.apply_settings(profile["settings"])
        self._w.media_type_combo.setCurrentIndex(self._w.media_type_combo.findData(self._w.options_panel.media_type()))
        self._w.folder_edit.setText(profile.get("destination") or profile["settings"].get("folder", ""))
        self._w.options_panel.quality_preset_combo.setCurrentText(quick_preset)
        format_intent = profile.get("format", {})
        selector = format_intent.get("selector") or QUALITY_PRESET_MAP.get(quick_preset)
        if quick_preset == "Audio only":
            selector = None
        self._w._pending_quality_preset = selector
        media_type = self._w.options_panel.media_type()
        advanced = self._w.options_panel.advanced_formats()

        for url, tab in self._w.video_tabs.items():
            if not tab.check_result or not tab.check_result.get("valid"):
                tab.apply_preset_format_selector(selector)
                tab.video_bitrate_limit = (
                    int(format_intent["vbr"]) if _ascii_digits(format_intent.get("vbr", "")) else None
                )
                continue
            tab.apply_preset_format_selector(selector)
            tab.video_bitrate_limit = int(format_intent["vbr"]) if _ascii_digits(format_intent.get("vbr", "")) else None
            quality = format_intent.get("quality", "")
            if media_type == "video":
                if advanced and tab.video_format_map:
                    format_id = format_intent.get("format_id", "")
                    label = next(
                        (name for name, info in tab.video_format_map.items() if info.get("format_id") == format_id),
                        None,
                    )
                    height = int(format_intent["height"]) if _ascii_digits(format_intent.get("height", "")) else None
                    if label:
                        tab.quality_combo.setCurrentText(label)
                    elif height:
                        label = min(
                            tab.video_format_map,
                            key=lambda name: abs((tab.video_format_map[name].get("height") or 0) - height),
                        )
                        tab.quality_combo.setCurrentText(label)
                else:
                    if quality not in [tab.quality_combo.itemText(i) for i in range(tab.quality_combo.count())]:
                        height = format_intent.get("height", "")
                        quality = f"{height}p" if height else self._w.options_panel.preferred_quality()
                    tab.apply_preferred_quality("video", False, quality)
                for combo, key in ((tab.fps_combo, "fps"), (tab.vcodec_combo, "vcodec"), (tab.acodec_combo, "acodec")):
                    index = combo.findText(format_intent.get(key, ""))
                    if index >= 0:
                        combo.setCurrentIndex(index)
            else:
                try:
                    wanted_bitrate = float(format_intent.get("bitrate") or 0)
                    if not math.isfinite(wanted_bitrate):
                        wanted_bitrate = 0.0
                except (TypeError, ValueError, OverflowError):  # hand-edited / imported profile
                    wanted_bitrate = 0.0
                audio_formats = tab.check_result.get("audio_formats", [])
                if wanted_bitrate and audio_formats:
                    nearest = min(audio_formats, key=lambda item: abs((item.get("abr") or 0) - wanted_bitrate))
                    label = next(
                        (name for name, fid in tab.audio_format_map.items() if fid == nearest.get("format_id")), None
                    )
                    if label:
                        tab.quality_combo.setCurrentText(label)
            tab.update_size_estimate(media_type, advanced)
            self._w._refresh_card_for_url(url)

        self._w._refresh_all_quality_options()

    def _open_format_dialog(self) -> None:
        tab = self._w._selected_tab()
        if tab is None:
            QMessageBox.information(
                self._w,
                tr("Format", "MainWindow"),
                tr("Select a link card first.", "MainWindow"),
            )
            return
        dlg = FormatDialog(tab, self._w.options_panel, self._w)
        if dlg.exec():
            self._w._refresh_all_quality_options()
            self._w._refresh_format_summary()
            if self._w._selected_url:
                self._w._refresh_card_for_url(self._w._selected_url)

    def _refresh_download_reason(self) -> None:
        """A disabled Download button says why, as a tooltip."""
        if not hasattr(self._w, "add_all_btn"):
            return
        total = len(self._w.video_tabs)
        if self._w._checking_count > 0:
            reason = tr("Waiting for the links to be checked", "MainWindow")
        elif total == 0:
            reason = tr("Add a link to start", "MainWindow")
        elif not any(t.check_result and t.check_result.get("valid") for t in self._w.video_tabs.values()):
            reason = tr("None of the links can be downloaded. Open a link card to see why.", "MainWindow")
        else:
            reason = tr("Add the checked links to the queue", "MainWindow")
        self._w.add_all_btn.setToolTip(reason)
        self._w._refresh_selection_button()
        self._w.add_all_btn.setAccessibleDescription(reason)

    def _sync_package_visibility(self) -> None:
        """Simple mode hides the package name until it can matter (more than one link)."""
        edit = getattr(self._w, "package_edit", None)
        if edit is None:
            return
        simple = self._w.settings.get("ui_level") == "simple"
        edit.setVisible(not simple or len(self._w.video_tabs) > 1 or bool(edit.text().strip()))

    def _update_add_all_button(self) -> None:
        self._w._update_add_all_state()
        self._w._sync_package_visibility()

    def _update_add_all_state(self) -> None:
        self._w._refresh_format_summary()
        self._w._refresh_download_reason()
        total = len(self._w.video_tabs)
        if self._w._checking_count > 0:
            done = max(0, total - self._w._checking_count)
            self._w.add_all_btn.set_icon_name(None)
            self._w.add_all_btn.setText(
                tr("Checking links... ({done}/{total})", "MainWindow").format(done=done, total=total)
            )
            self._w.add_all_btn.setEnabled(False)
            self._w._sticky_summary.setText(
                tr("Checking {checking} of {total} link(s)...", "MainWindow").format(
                    checking=self._w._checking_count,
                    total=total,
                )
            )
            return
        if total == 0:
            self._w.add_all_btn.set_icon_name("download")
            self._w.add_all_btn.setText(tr("Download", "MainWindow"))
            self._w.add_all_btn.setEnabled(False)
            self._w._sticky_summary.setText("")
            return
        valid_count = sum(1 for t in self._w.video_tabs.values() if t.check_result and t.check_result.get("valid"))
        if valid_count == 0:
            self._w.add_all_btn.set_icon_name("download")
            self._w.add_all_btn.setText(tr("Download", "MainWindow"))
            self._w.add_all_btn.setEnabled(False)
            self._w._sticky_summary.setText(tr("No valid links.", "MainWindow"))
        else:
            label = (
                tr("Download ({count} video)", "MainWindow")
                if valid_count == 1
                else tr("Download ({count} videos)", "MainWindow")
            )
            self._w.add_all_btn.set_icon_name("download")
            self._w.add_all_btn.setText(label.format(count=valid_count))
            self._w.add_all_btn.setEnabled(True)
            self._w._sticky_summary.setText(tr("{count} link(s) ready.", "MainWindow").format(count=valid_count))

    def _retry_failed_checks(self) -> None:
        """Drops the cached failure for each failed URL so _scan_urls
        will actually re-run the check instead of hitting the cache,
        then clears the banner.

        Also removes each failed URL's tab/card first. _scan_urls only
        creates a tab for URLs not already in video_tabs (see its
        `if url not in self._w.video_tabs: self._w._add_video_tab(url)`
        loop), and a failed check leaves the tab in place in the
        invalid state - so without this, "Retry" would clear the cache,
        call _scan_urls, and dispatch nothing, because the existing
        (failed) tab would be reused as-is. Popping the tab forces
        _scan_urls to re-add it, which is what actually triggers the
        background check."""
        for url in list(self._w._failed_check_urls):
            self._w._url_cache.pop(url, None)
            self._w._remove_video_tab(url)
        self._w._failed_check_urls.clear()
        self._w._dismiss_banner("check_failed")
        self._w._scan_urls()

    def _recheck_url(self, url: str) -> None:
        """Force a fresh link check for `url`, bypassing the cache.

        Wired to the "expired_url" banner's "Re-check link" action: a
        signed URL whose token has expired needs a fresh extraction,
        which the cached ``check_result`` won't provide. Removing the
        tab first is required for the same reason documented on
        ``_retry_failed_checks`` — ``_scan_urls`` only dispatches a
        fresh check for URLs *not* already present in ``video_tabs``,
        so a stale failed tab would otherwise be reused."""
        self._w._url_cache.pop(url, None)
        self._w._remove_video_tab(url)
        self._w._dismiss_banner("expired_url")
        self._w._scan_urls()

    def _on_quality_selected(self, url: str) -> None:
        tab = self._w.video_tabs.get(url)
        if tab is not None:
            # L6: any manual change to the quality / fps / codec combos
            # means the user no longer wants whatever preset was active.
            # Two problems if we don't clear it:
            #  1. The preset combo keeps showing "1080p H.264" while the
            #     tab's actual quality is different.
            #  2. Worse: `preset_format_selector` still holds the
            #     preset's full selector, and build_media_options uses
            #     it in preference to the quality combo — so the manual
            #     change was silently ignored at download time.
            if tab.preset_format_selector is not None:
                tab.apply_preset_format_selector(None)
            # N2: links added after this must not pick up the old preset.
            self._w._pending_quality_preset = None
            # Clear the combo (blockSignals to avoid re-entering the
            # preset-applied path via currentTextChanged). This is the
            # "no preset is currently active" signal.
            if self._w.options_panel.quality_preset_combo.currentText():
                self._w.options_panel.quality_preset_combo.blockSignals(True)
                self._w.options_panel.quality_preset_combo.setCurrentIndex(0)
                self._w.options_panel.quality_preset_combo.blockSignals(False)
            tab.update_size_estimate(self._w.options_panel.media_type(), self._w.options_panel.advanced_formats())

    def _refresh_all_quality_options(self) -> None:
        for url, tab in self._w.video_tabs.items():
            tab.refresh_quality_options(
                self._w.options_panel.media_type(),
                self._w.options_panel.advanced_formats(),
                self._w.options_panel.preferred_quality(),
            )
            self._w._refresh_card_for_url(url)
        self._w._refresh_format_summary()

    def _apply_preferred_quality_to_all(self) -> None:
        if self._w.options_panel.advanced_formats():
            self._w.log(
                "Preferred quality applies to the simple resolution list - uncheck "
                "'Show advanced formats' to use it, or set each tab's format by hand."
            )
            return
        target = self._w.options_panel.preferred_quality()
        applied = sum(
            1
            for tab in self._w.video_tabs.values()
            if tab.apply_preferred_quality(self._w.options_panel.media_type(), False, target)
        )
        if applied:
            self._w.log(f"Applied preferred quality ({target}) to {applied} checked video(s).")
            for url in self._w.video_tabs:
                self._w._refresh_card_for_url(url)
        else:
            self._w.log("No checked videos to apply preferred quality to yet.")

    def _apply_selected_format_to_all(self) -> None:
        """Phase 3: "Apply to all" button handler.

        Copies the selected card's format choices (quality, bitrate
        limit, fps, codecs) to every other card that has a valid check
        result. Source card comes from self._w._selected_tab() (a lookup
        by self._w._selected_url) instead of Phase 2's
        video_stack.currentWidget(), and each affected card is
        re-rendered at the end so its "1080p · H.264" summary chip
        reflects the newly-copied format."""
        source = self._w._selected_tab()
        if source is None or not source.check_result or not source.check_result.get("valid"):
            return

        media_type = self._w.options_panel.media_type()
        advanced = self._w.options_panel.advanced_formats()
        source_quality = source.quality_combo.currentText()
        selector = source.preset_format_selector
        applied = 0

        for target in self._w.video_tabs.values():
            if target is source or not target.check_result or not target.check_result.get("valid"):
                continue

            target.apply_preset_format_selector(selector)
            if media_type == "video":
                target.video_bitrate_limit = source.video_bitrate_limit
                if advanced:
                    source_info = source.video_format_map.get(source_quality) or {}
                    wanted_height = source_info.get("height")
                    choices = target.video_format_map
                    if source_quality in choices:
                        target.quality_combo.setCurrentText(source_quality)
                    elif choices and wanted_height:
                        nearest = min(
                            choices,
                            key=lambda label: abs((choices[label].get("height") or 0) - wanted_height),
                        )
                        target.quality_combo.setCurrentText(nearest)
                else:
                    target.apply_preferred_quality("video", False, source_quality)
                    if not advanced:
                        for source_combo, target_combo in (
                            (source.fps_combo, target.fps_combo),
                            (source.vcodec_combo, target.vcodec_combo),
                            (source.acodec_combo, target.acodec_combo),
                        ):
                            index = target_combo.findText(source_combo.currentText())
                            if index >= 0:
                                target_combo.setCurrentIndex(index)
            else:
                source_id = source.audio_format_map.get(source_quality)
                source_format = next(
                    (fmt for fmt in source.check_result.get("audio_formats", []) if fmt.get("format_id") == source_id),
                    None,
                )
                if source_format and target.audio_format_map:
                    source_bitrate = source_format.get("abr") or 0
                    target_formats = target.check_result.get("audio_formats", [])
                    nearest_format = (
                        min(
                            target_formats,
                            key=lambda fmt: abs((fmt.get("abr") or 0) - source_bitrate),
                        )
                        if target_formats
                        else None
                    )
                    if nearest_format:
                        label = next(
                            (
                                name
                                for name, format_id in target.audio_format_map.items()
                                if format_id == nearest_format.get("format_id")
                            ),
                            None,
                        )
                        if label:
                            target.quality_combo.setCurrentText(label)

            target.update_size_estimate(media_type, advanced)
            # Re-render every affected card so its format summary chip
            # reflects the newly-copied format.
            url_for_target = next(
                (u for u, t in self._w.video_tabs.items() if t is target),
                None,
            )
            if url_for_target:
                self._w._refresh_card_for_url(url_for_target)
            applied += 1

        self._w.log(tr("Applied the selected format to {count} other link(s).", "MainWindow").format(count=applied))
        self._w._refresh_format_summary()

    def _apply_quality_preset_to_all(self, selector: str | None) -> None:
        preset_name = self._w.options_panel.quality_preset_combo.currentText()
        if selector is None:
            self._w.media_type_combo.setCurrentIndex(self._w.media_type_combo.findData("audio"))
            self._w.log(f"Applied preset '{preset_name}': media type set to Audio.")
            return
        self._w.media_type_combo.setCurrentIndex(self._w.media_type_combo.findData("video"))
        applied = sum(1 for tab in self._w.video_tabs.values() if tab.apply_preset_format_selector(selector))
        if applied:
            self._w.log(f"Applied preset '{preset_name}' to {applied} checked video(s).")
            for url in self._w.video_tabs:
                self._w._refresh_card_for_url(url)
        else:
            self._w.log(f"Preset '{preset_name}' will apply to videos as they finish checking.")
        self._w._pending_quality_preset = selector
