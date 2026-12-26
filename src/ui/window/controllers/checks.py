"""ChecksMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""

import time

from PySide6.QtCore import QTimer

from core import shortcuts as shortcut_defaults
from core import utils as command_search
from core.base import (
    tr,
)
from core.processing import media as format_choice
from core.processing import media as raw_options
from core.utils import (
    categorize_error,
)
from ui.dialogs.dialogs import (
    format_summary_text,
)
from ui.pages.panels import RawOptionsDialog
from ui.system.tools import AppearanceDialog
from ui.window.main_helpers import (
    _NAV_ITEMS,
)


class ChecksController:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    def __init__(self, window):
        self._w = window

    def _reset_tab_filters(self, url: str) -> None:
        """Reset FPS/vcodec/acodec filters to "Any" on the given tab.

        Called from the filter-mismatch banner's "Reset to Any" action
        after a user narrowed one of these filters to a value no format
        for the link offers. Without this, yt-dlp silently falls back
        to ``best`` (the ``<=?`` clause makes yt-dlp treat the missing
        field as "unknown, passes"), which looks like the filter was
        ignored — the user needs an explicit way to drop the dead
        filter, not just a warning that it won't match."""
        tab = self._w.video_tabs.get(url)
        if tab is None:
            return
        any_label = tr("Any", "VideoTab")
        for combo in (tab.fps_combo, tab.vcodec_combo, tab.acodec_combo):
            combo.blockSignals(True)
            combo.setCurrentText(any_label)
            combo.blockSignals(False)
        tab.update_size_estimate(
            self._w.options_panel.media_type(),
            self._w.options_panel.advanced_formats(),
        )
        self._w._refresh_card_for_url(url)
        self._w._dismiss_banner(f"filter_mismatch_{url}")
        self._w.log(f"Reset format filters to Any for {url}")

    def _refresh_format_summary(self) -> None:
        self._sync_simple_picker()
        tab = self._w._selected_tab()
        if tab is None:
            self._w._format_summary_label.setText(tr("Add a link to choose its format", "MainWindow"))
            return
        result = tab.check_result or {}
        if result.get("valid") and result.get("direct"):
            self._w._format_summary_label.setText(
                tr("Saved as it is: {summary}", "MainWindow").format(summary=self._w._file_summary(result))
            )
            return
        self._w._format_summary_label.setText(
            tr("Selected: {summary}", "MainWindow").format(
                summary=format_summary_text(tab, self._w.options_panel),
            )
        )

    def _build_commands(self) -> list:
        Command = command_search.Command
        nav = tr("Go to", "MainWindow")
        commands = [
            Command(
                f"go.{name}",
                f"{nav} {tr(label, 'MainWindow')}",
                tr("Navigate", "MainWindow"),
                (name,),
                shortcut_defaults.ACTIONS.get(f"go.{name}", ("", ""))[1],
                icon_name,
                lambda n=name: self._w._show_page(n),
            )
            for name, icon_name, label in _NAV_ITEMS
        ]
        commands += [
            Command(
                "url.focus",
                tr("Paste or type a link", "MainWindow"),
                tr("Download", "MainWindow"),
                ("add", "url", "new"),
                "Ctrl+N",
                "link",
                lambda: (self._w._show_page("download"), self._w._focus_url_box()),
            ),
            Command(
                "url.clear",
                tr("Clear all links", "MainWindow"),
                tr("Download", "MainWindow"),
                ("remove", "reset"),
                "",
                "trash-2",
                self._w._clear_urls,
            ),
            Command(
                "level.simple",
                tr("Use the Simple download screen", "MainWindow"),
                tr("Interface", "MainWindow"),
                ("easy", "basic"),
                "",
                "sparkles",
                lambda: self._w.level_switch.setValue("simple"),
                lambda: self._w.level_switch.value() != "simple",
            ),
            Command(
                "level.advanced",
                tr("Use the Advanced download screen", "MainWindow"),
                tr("Interface", "MainWindow"),
                ("power", "expert", "profile"),
                "",
                "sliders-horizontal",
                lambda: self._w.level_switch.setValue("advanced"),
                lambda: self._w.level_switch.value() != "advanced",
            ),
            Command(
                "options.advanced",
                tr("Advanced options...", "MainWindow"),
                tr("Download", "MainWindow"),
                ("settings", "format", "subtitles"),
                "",
                "settings",
                self._w._open_advanced_options,
            ),
            Command(
                "settings.search",
                tr("Search settings", "MainWindow"),
                tr("Settings", "MainWindow"),
                ("find", "option", "preferences"),
                "",
                "search",
                self._w._focus_settings_search,
            ),
            Command(
                "subscriptions.open",
                tr("Subscriptions...", "MainWindow"),
                tr("Download", "MainWindow"),
                ("channel", "playlist", "watch", "new videos", "follow"),
                "",
                "bell",
                self._w._open_subscriptions,
            ),
            Command(
                "library.open",
                tr("Open the Library (thumbnail grid)", "MainWindow"),
                tr("History", "MainWindow"),
                ("thumbnails", "grid", "browse", "downloads", "favourites", "tags"),
                "",
                "folder-open",
                self._w._open_library_view,
            ),
            Command(
                "library.storage",
                tr("Storage and clean-up...", "MainWindow"),
                tr("History", "MainWindow"),
                ("disk", "space", "largest", "delete"),
                "",
                "folder-open",
                lambda: (self._w._show_page("history"), self._w.history_widget._show_storage()),
            ),
            Command(
                "library.check",
                tr("Check a folder for damaged files...", "MainWindow"),
                tr("History", "MainWindow"),
                ("integrity", "verify", "corrupt", "truncated"),
                "",
                "folder-open",
                lambda: (self._w._show_page("history"), self._w.history_widget._check_folder()),
            ),
            Command(
                "raw.options",
                tr("Raw yt-dlp options...", "MainWindow"),
                tr("Power", "MainWindow"),
                ("flags", "cli", "command line", "arguments"),
                "",
                "terminal",
                self._open_raw_options,
            ),
            Command(
                "ui.toolkit.kit.toggle",
                tr("Switch light / dark theme", "MainWindow"),
                tr("Appearance", "MainWindow"),
                ("dark mode", "light mode", "theme"),
                "",
                "moon",
                self._w._toggle_theme,
            ),
            Command(
                "appearance",
                tr("Colour and effects...", "MainWindow"),
                tr("Appearance", "MainWindow"),
                ("accent", "mica", "acrylic", "color", "colour", "wallpaper", "material"),
                "",
                "palette",
                self._open_appearance_dialog,
            ),
            Command(
                "deps.check",
                tr("Check dependencies", "MainWindow"),
                tr("Tools", "MainWindow"),
                ("ffmpeg", "yt-dlp", "update"),
                "F5",
                "stethoscope",
                self._w._manual_dependency_check,
            ),
            Command(
                "shortcuts",
                tr("Keyboard shortcuts", "MainWindow"),
                tr("Help", "MainWindow"),
                ("keys", "hotkeys", "help"),
                "F1",
                "keyboard",
                self._w._edit_shortcuts,
            ),
        ]
        # Show the keys the person actually uses (they can change them under Settings > General).
        import dataclasses

        from core import shortcuts

        bindings = shortcuts.effective(self._w.settings.get("shortcuts"))
        return [dataclasses.replace(c, shortcut=bindings[c.id]) if c.id in bindings else c for c in commands]

    def _open_appearance_dialog(self) -> None:
        AppearanceDialog(self._w.appearance, self._w).exec()

    def _open_raw_options(self) -> None:
        dialog = RawOptionsDialog(self._w.settings.get("raw_ydl_options", ""), self._w)
        if not dialog.exec():
            return
        text = dialog.text().strip()
        self._w.settings["raw_ydl_options"] = text
        raw_options.set_active(text)
        self._w.log(
            "Raw yt-dlp options cleared."
            if not text
            else f"Raw yt-dlp options saved ({raw_options.active().count} applied)."
        )

    def _apply_ui_level(self, level) -> None:
        level = format_choice.normalize_ui_level(level)
        self._w.settings["ui_level"] = level
        simple = level == "simple"
        for widget in getattr(self._w, "_advanced_only_widgets", []):
            widget.setVisible(not simple)
        self._w.simple_picker.setVisible(simple)
        if hasattr(self._w, "level_switch"):
            self._w.level_switch.setValue(level, emit=False)
        self._w._enforce_file_mode_visibility()
        self._w._sync_package_visibility()

    def _on_ui_level_changed(self, level) -> None:
        self._apply_ui_level(level)
        self._sync_simple_picker()

    def _sync_simple_picker(self) -> None:
        picker = getattr(self._w, "simple_picker", None)
        if picker is None or getattr(self._w, "_simple_syncing", False):
            return
        tab = self._w._selected_tab()
        result = tab.check_result if tab is not None else None
        if not (result and result.get("valid")):
            picker.clear()
        elif self._w.options_panel.media_type() == "audio":
            picker.set_unavailable(tr("Audio only: the best audio quality is used.", "MainWindow"))
        elif self._w.options_panel.advanced_formats() or tab.preset_format_selector:
            picker.set_unavailable(tr("A custom format is active. Switch to Advanced to change it.", "MainWindow"))
        else:
            picker.set_state(
                result.get("formats") or [],
                tab.quality_combo.currentText() or "Best",
                self._w.options_panel.container(),
            )

    def _on_simple_quality(self, quality: str) -> None:
        tab = self._w._selected_tab()
        if tab is None:
            return
        self._w._simple_syncing = True
        try:
            if tab.quality_combo.findText(quality) >= 0:
                tab.quality_combo.setCurrentText(quality)
            self._w._refresh_card_for_url(self._w._selected_url)
        finally:
            self._w._simple_syncing = False
        self._refresh_format_summary()

    def _on_simple_container(self, container: str) -> None:
        self._w._simple_syncing = True
        try:
            self._w.options_panel.container_combo.setCurrentText(container)
        finally:
            self._w._simple_syncing = False
        self._refresh_format_summary()

    def _on_tab_check_complete(self, url: str, result: dict, expected_tab=None) -> None:
        if self._w._sub_auto_queue:
            QTimer.singleShot(0, self._w._maybe_auto_queue_subscription)
        tab = self._w.video_tabs.get(url)
        if tab is None or (expected_tab is not None and tab is not expected_tab):
            # N11: the link was removed (or removed and re-added) while this
            # check ran; its result belongs to a tab that no longer exists.
            # _remove_video_tab already took it out of the checking count.
            self._w._update_add_all_button()
            return
        self._w._checking_count = max(0, self._w._checking_count - 1)

        # N3: only successful checks are cached. A failed one (login
        # required, region block) must be re-run after the user changes
        # cookies or logs in, not served from cache for ten minutes.
        if result.get("valid"):
            self._w._url_cache[url] = (time.time(), result)
            self._w._forget_failed_check(url)
        tab.set_result(result)
        self._w._sync_file_mode()

        if not result.get("valid"):
            self._w.log(f"Check failed: {url} - {result.get('error', '')}")
            self._w._refresh_card_for_url(url)
            self._w._update_add_all_button()
            category = categorize_error(result.get("error", "")).get("category")

            # Phase 6: a network failure is the one class of error the
            # user can usually fix and re-try immediately, so it earns a
            # persistent banner with a Retry action instead of a toast
            # that vanishes before they can act on it.
            if category in ("network", "timeout"):
                self._w._failed_check_urls.add(url)
                self._w._show_banner(
                    "check_failed",
                    "error",
                    tr(
                        "{count} link check(s) failed due to a network problem.",
                        "MainWindow",
                    ).format(count=len(self._w._failed_check_urls)),
                    tr("Retry", "MainWindow"),
                    self._w._retry_failed_checks,
                )
            elif category == "host_not_found":
                # A mistyped link ("nvngx.nvng") fails the same way as a lost connection does; say what is most
                # likely, and name the host so the typo is easy to spot.
                try:
                    from urllib.parse import urlparse as _urlparse

                    bad_host = _urlparse(url if "//" in url else "//" + url).hostname or url
                except ValueError:
                    bad_host = url
                self._w._show_banner(
                    "bad_host",
                    "warning",
                    tr(
                        "No site was found for {host}. Check the link for a typing mistake. "
                        "If other sites do not open either, check your internet connection.",
                        "MainWindow",
                    ).format(host=bad_host),
                )
            elif category == "unsupported":
                # Site-support diagnostic: yt-dlp has no suitable
                # extractor for this URL. The banner's "View supported
                # sites" action opens the extractor list pre-filtered
                # to the failing host, so the user can immediately
                # see whether (a) the site isn't supported at all, or
                # (b) they pasted a URL shape the site's extractor
                # doesn't match (e.g. a search page rather than a
                # video page).
                try:
                    from urllib.parse import urlparse as _urlparse

                    host = (_urlparse(url).hostname or "").lower()
                except (ValueError, AttributeError):
                    host = ""
                if host.startswith("www."):
                    host = host[4:]
                self._w._show_banner(
                    "unsupported_url",
                    "warning",
                    tr(
                        "yt-dlp couldn't find an extractor for "
                        "{host_or_url}. The URL may be to a page "
                        "yt-dlp doesn't handle, or the site isn't "
                        "supported at all.",
                        "MainWindow",
                    ).format(host_or_url=host or url),
                    tr("View supported sites", "MainWindow"),
                    lambda h=host: self._w._open_supported_sites(h),
                )
            elif category in ("login", "age_restricted"):
                # Both classes are cookie-fixable; show a distinct
                # message for each so the user knows whether they need
                # to log in or specifically prove their age.
                #
                # #9: the previous action opened the *manage* dialog,
                # which requires the user to already have a cookie file
                # or browser source. The direct fix is the in-app login
                # browser: click, log in, save the session as a
                # profile. Falls back to "Manage cookie profiles" when
                # QtWebEngine isn't installed.
                if category == "age_restricted":
                    message = tr(
                        "This content requires age verification. Log "
                        "into the site (or save cookies from a browser "
                        "where you're already age-verified) and pick "
                        "the resulting profile in Advanced options "
                        "\u2192 Authentication.",
                        "MainWindow",
                    )
                    banner_id = "age_restricted"
                else:
                    message = tr(
                        "This link needs a login. Log in to the site "
                        "(or save cookies from a browser where you're "
                        "already signed in) and pick the resulting "
                        "profile in Advanced options \u2192 "
                        "Authentication.",
                        "MainWindow",
                    )
                    banner_id = "login_required"
                from ui.dialogs.dialogs import webengine_available

                if webengine_available():
                    action_text = tr("Log in & save cookies", "MainWindow")
                    action = self._w._open_login_browser
                else:
                    action_text = tr("Manage cookie profiles", "MainWindow")
                    action = self._w._open_cookie_profiles_dialog
                self._w._show_banner(banner_id, "warning", message, action_text, action)
            elif category == "extraction":
                self._w._show_banner(
                    "extraction_failed",
                    "warning",
                    tr(
                        "yt-dlp couldn't parse this page. The site may "
                        "have changed since your yt-dlp was last updated.",
                        "MainWindow",
                    ),
                    tr("Update yt-dlp", "MainWindow"),
                    lambda: self._w._check_ytdlp_update(silent=False),
                )
            elif category == "drm":
                self._w._show_banner(
                    "drm_protected",
                    "warning",
                    tr(
                        "This content is DRM-protected, which yt-dlp can't download. Try a different source.",
                        "MainWindow",
                    ),
                    tr("Open page in browser", "MainWindow"),
                    lambda u=url: self._w._open_url_in_browser(u),
                )
            elif category == "expired_url":
                # Dismiss first so a re-trigger on another URL installs
                # a fresh per-URL action closure (see the filter-mismatch
                # banner for the same reasoning).
                self._w._dismiss_banner("expired_url")
                self._w._show_banner(
                    "expired_url",
                    "warning",
                    tr(
                        "This link's signed URL has expired. Re-check it to fetch a fresh signed URL.",
                        "MainWindow",
                    ),
                    tr("Re-check link", "MainWindow"),
                    lambda u=url: self._w._recheck_url(u),
                )
            elif category == "rate_limit":
                self._w._show_banner(
                    "rate_limit",
                    "warning",
                    tr(
                        "The server is rate-limiting requests. Wait a "
                        "few minutes before retrying, or open network "
                        "options to lower the parallelism.",
                        "MainWindow",
                    ),
                    tr("Open network options", "MainWindow"),
                    lambda: self._w._open_advanced_options("Network"),
                )
            elif category == "region":
                self._w._show_banner(
                    "region_blocked",
                    "warning",
                    tr(
                        "This content is blocked in your region. A VPN or proxy may help.",
                        "MainWindow",
                    ),
                    tr("Open network options", "MainWindow"),
                    lambda: self._w._open_advanced_options("Network"),
                )
            return

        tab.refresh_quality_options(
            self._w.options_panel.media_type(),
            self._w.options_panel.advanced_formats(),
            self._w.options_panel.preferred_quality(),
        )
        saved_settings = self._w._pending_history_settings.pop(url, None)
        if saved_settings:
            self._w._restore_history_tab_settings(tab, saved_settings)
        self._w.log(f"Checked: {result['info'].get('title', url)}")
        self._w._refresh_card_for_url(url)
        if url == self._w._selected_url:
            self._refresh_format_summary()
        self._w._update_add_all_button()
        # Item 1 + item 5: actionable diagnostics right after the check
        # completes, so a user who set a size cap or a specific
        # FPS/codec filter finds out immediately when the check proves
        # it can't be satisfied.
        self._w._check_user_constraints_after_check(url, result)
