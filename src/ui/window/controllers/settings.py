"""SettingsMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from core.base import tr
from core.formatting import format_timestamp_localized
from ui.window.main_support import _muted


class SettingsController:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def __init__(self, window):
        self._w = window

    def _add_reset_button(self, page, stable_id: str) -> None:
        """Put "Reset this group" at the bottom of a settings page whose controls the options panel owns."""
        from ui.window.settings_nav import RESETTABLE

        if stable_id not in RESETTABLE or page.widget() is None or page.widget().layout() is None:
            return
        button = QPushButton(tr("Reset this group to the defaults", "MainWindow"))
        button.setObjectName("resetGroupButton")
        button.setToolTip(
            tr(
                "Puts the settings on this page back to their defaults. Your downloads and history are not touched, and so are light or dark mode and anything you typed yourself, such as commands and addresses.",
                "MainWindow",
            )
        )
        button.clicked.connect(lambda: self._w._reset_settings_group(stable_id))
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button)
        page.widget().layout().addLayout(row)

    def _reset_settings_group(self, stable_id: str, ask: bool = True) -> bool:
        """Put the settings of one group back to the defaults and show them. Returns whether it was done."""
        from core.base import validate_settings
        from ui.window.settings_nav import APPLIED_GROUPS, RESETTABLE

        keys = RESETTABLE.get(stable_id)
        if not keys:
            return False
        if ask:
            box = QMessageBox(
                QMessageBox.Question,
                tr("Reset this group", "MainWindow"),
                tr("Put every {group} setting back to its default?", "MainWindow").format(
                    group=tr(stable_id, "SettingsNavigation")
                ),
                QMessageBox.Yes | QMessageBox.No,
                self._w,
            )
            box.setDefaultButton(QMessageBox.No)
            if box.exec() != QMessageBox.Yes:
                return False
        defaults = validate_settings({})
        if stable_id in APPLIED_GROUPS:
            return self._reset_applied_group(stable_id, keys, defaults)
        current = self._w._current_settings_dict()
        for key in keys:
            if key in defaults:
                current[key] = defaults[key]
        self._w.options_panel.apply_settings(current)
        self._w.settings.update({k: defaults[k] for k in keys if k in defaults})
        self._w._save_settings_now()
        self._w._refresh_settings_marks()
        self._w._toast(
            tr("{group} settings are back to the defaults.", "MainWindow").format(
                group=tr(stable_id, "SettingsNavigation")
            )
        )
        return True

    def _reset_applied_group(self, stable_id: str, keys: tuple[str, ...], defaults: dict) -> bool:
        """Reset a group whose controls act at once: update the settings, then let the apply path move the widgets."""
        new = dict(self._w.settings)
        new.update({k: defaults[k] for k in keys if k in defaults})
        if stable_id == "Appearance":
            for key in ("ui_density", "ui_layout_direction"):
                combo = getattr(self._w, "density_combo" if key == "ui_density" else "layout_direction_combo", None)
                if combo is not None and key in new:
                    idx = combo.findData(new[key])
                    combo.blockSignals(True)
                    combo.setCurrentIndex(idx if idx >= 0 else 0)
                    combo.blockSignals(False)
        self._w._apply_window_level_settings(new)
        if stable_id == "Appearance":
            self._w._apply_theme(self._w.dark_mode)
        self._w._save_settings_now()
        self._w._refresh_settings_marks()
        self._w._toast(
            tr("{group} settings are back to the defaults.", "MainWindow").format(
                group=tr(stable_id, "SettingsNavigation")
            )
        )
        return True

    def _show_crash_recovery_report(self) -> None:
        """PART 2: on startup after an unclean exit, tell the user what
        the app restored. The queue-restore prompt (if any) has already
        run, so `queue_items` reflects the post-restore state."""
        ts = self._w._previous_crash_timestamp
        if ts is None:
            return
        try:
            when = format_timestamp_localized(ts, with_time=True)
        except (OSError, ValueError, OverflowError):
            when = ""
        restored = len(self._w.queue_manager.queue_items)
        done = sum(1 for it in self._w.queue_manager.queue_items.values() if it.get("status") == "Done")
        failed = sum(1 for it in self._w.queue_manager.queue_items.values() if it.get("status") == "Failed")
        history_count = len(self._w.history_widget.history)
        lines = [
            tr("The previous session ended unexpectedly.", "MainWindow"),
        ]
        if when:
            lines.append(tr("Last known activity: {when}", "MainWindow").format(when=when))
        lines.append("")
        lines.append(tr("Restored from disk:", "MainWindow"))
        lines.append(
            tr("  • {n} download(s) in the queue ({d} done, {f} failed)", "MainWindow").format(
                n=restored, d=done, f=failed
            )
        )
        lines.append(
            tr("  • {n} history entr(y/ies)", "MainWindow").format(
                n=history_count,
            )
        )
        lines.append("")
        lines.append(
            tr(
                "Not restored: any in-flight downloads whose progress "
                "wasn't saved within 30s of the crash; partial files "
                "remain on disk and will resume if re-queued.",
                "MainWindow",
            )
        )
        QMessageBox.information(
            self._w,
            tr("Crash recovery", "MainWindow"),
            "\n".join(lines),
        )

    def _show_developer_log(self) -> None:
        self._w._show_page("settings")
        self._w._show_settings_category("Developer")
        self._w.log_box.setFocus()

    def _browse_settings_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self._w, "Choose download folder", self._w.settings_folder_edit.text()
        )
        if chosen:
            self._w.settings_folder_edit.setText(chosen)

    def _build_appearance_box(self) -> QGroupBox:
        box = QGroupBox(tr("Appearance", "MainWindow"))
        outer = QVBoxLayout(box)

        theme_row = QHBoxLayout()
        self._w.theme_btn = QPushButton("\U0001f319  " + tr("Dark mode", "MainWindow"))
        self._w.theme_btn.clicked.connect(self._w._toggle_theme)
        theme_row.addWidget(self._w.theme_btn)

        self._w.effects_btn = QPushButton(tr("Colour and effects...", "MainWindow"))
        self._w.effects_btn.clicked.connect(self._w._open_appearance_dialog)
        theme_row.addWidget(self._w.effects_btn)

        self._w.follow_system_check = QCheckBox(tr("Follow system", "MainWindow"))
        self._w.follow_system_check.toggled.connect(self._w._on_follow_system_toggled)
        theme_row.addWidget(self._w.follow_system_check)
        theme_row.addStretch(1)
        outer.addLayout(theme_row)

        # Item 13: font-size selector. The four values are the only
        # ones persistence accepts; the combo is the sole UI for them.
        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel(tr("Font size:", "MainWindow")))
        self._w.font_scale_combo = QComboBox()
        for pct, label in (
            (90, tr("Small (90%)", "MainWindow")),
            (100, tr("Normal (100%)", "MainWindow")),
            (115, tr("Large (115%)", "MainWindow")),
            (130, tr("Extra Large (130%)", "MainWindow")),
        ):
            self._w.font_scale_combo.addItem(label, pct)
        idx = self._w.font_scale_combo.findData(self._w.settings.get("ui_font_scale", 100))
        # Connect AFTER setCurrentIndex so initialization doesn't
        # fire _on_font_scale_changed and rebuild the stylesheet
        # before the rest of __init__ has finished.
        self._w.font_scale_combo.setCurrentIndex(idx if idx >= 0 else 1)
        self._w.font_scale_combo.currentIndexChanged.connect(self._w._on_font_scale_changed)
        scale_row.addWidget(self._w.font_scale_combo)
        scale_row.addStretch(1)
        outer.addLayout(scale_row)

        # Density: "compact" tightens padding so lists and forms show more rows.
        density_row = QHBoxLayout()
        density_row.addWidget(QLabel(tr("Density:", "MainWindow")))
        self._w.density_combo = QComboBox()
        self._w.density_combo.addItem(tr("Comfortable", "MainWindow"), "comfortable")
        self._w.density_combo.addItem(tr("Compact", "MainWindow"), "compact")
        idx = self._w.density_combo.findData(self._w.settings.get("ui_density", "comfortable"))
        self._w.density_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._w.density_combo.currentIndexChanged.connect(self._w._on_density_changed)
        density_row.addWidget(self._w.density_combo)
        density_row.addStretch(1)
        outer.addLayout(density_row)

        # PART 2: RTL layout support. "Auto" lets Qt follow the OS
        # locale; "LTR" / "RTL" force it. A manual override is useful
        # for RTL-language users on an LTR-locale OS (and vice-versa).
        rtl_row = QHBoxLayout()
        rtl_row.addWidget(QLabel(tr("Layout direction:", "MainWindow")))
        self._w.layout_direction_combo = QComboBox()
        for value, label in (
            ("auto", tr("Auto (follow system)", "MainWindow")),
            ("ltr", tr("Left-to-right", "MainWindow")),
            ("rtl", tr("Right-to-left", "MainWindow")),
        ):
            self._w.layout_direction_combo.addItem(label, value)
        idx = self._w.layout_direction_combo.findData(
            self._w.settings.get("ui_layout_direction", "auto"),
        )
        self._w.layout_direction_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._w.layout_direction_combo.currentIndexChanged.connect(self._w._on_layout_direction_changed)
        rtl_row.addWidget(self._w.layout_direction_combo)
        rtl_row.addStretch(1)
        outer.addLayout(rtl_row)
        return box

    def _on_density_changed(self, _index: int) -> None:
        self._w.settings["ui_density"] = self._w.density_combo.currentData() or "comfortable"
        self._w._apply_theme(self._w.dark_mode)

    def _on_layout_direction_changed(self, _index: int) -> None:
        value = self._w.layout_direction_combo.currentData() or "auto"
        self._w.settings["ui_layout_direction"] = value
        self._w._apply_theme(self._w.dark_mode)

    def _build_automation_box(self) -> QGroupBox:
        box = QGroupBox(tr("Automation", "MainWindow"))
        v = QVBoxLayout(box)

        self._w.clipboard_monitor_check = QCheckBox(tr("Watch clipboard for new video links", "MainWindow"))
        self._w.clipboard_monitor_check.toggled.connect(self._w._on_clipboard_monitor_toggled)
        v.addWidget(self._w.clipboard_monitor_check)

        self._w.drop_zone_check = QCheckBox(
            tr("Show the drop zone (a small always-on-top target for dropping links)", "MainWindow")
        )
        self._w.drop_zone_check.setToolTip(
            tr(
                "Drag links, magnets or link files from a browser or folder onto it from anywhere. Shortcut: Ctrl+Shift+D.",
                "MainWindow",
            )
        )
        self._w.drop_zone_check.toggled.connect(self._w._on_drop_zone_toggled)
        v.addWidget(self._w.drop_zone_check)

        api_row = QHBoxLayout()
        self._w.api_check = QCheckBox(
            tr("Local API for scripts, browser extension and AI assistants (this computer only)", "MainWindow")
        )
        self._w.api_check.setToolTip(tr("Listens on 127.0.0.1 only and needs the access token below.", "MainWindow"))
        self._w.api_check.toggled.connect(self._w._on_api_toggled)
        api_row.addWidget(self._w.api_check, 1)
        self._w.api_token_btn = QPushButton(tr("Copy API token", "MainWindow"))
        self._w.api_token_btn.clicked.connect(self._w._copy_api_token)
        api_row.addWidget(self._w.api_token_btn)
        self._w.api_token_new_btn = QPushButton(tr("New API token…", "MainWindow"))
        self._w.api_token_new_btn.setToolTip(tr("Replaces the token. The old one stops working at once.", "MainWindow"))
        self._w.api_token_new_btn.clicked.connect(self._w._rotate_api_token)
        api_row.addWidget(self._w.api_token_new_btn)
        v.addLayout(api_row)

        self._w.start_for_browser_check = QCheckBox(
            tr(
                "Start Media Downloader in the background when the browser extension sends a link and the app is closed",
                "MainWindow",
            )
        )
        self._w.start_for_browser_check.setToolTip(
            tr(
                "Starts a window-less copy that queues and downloads the link. Close that copy from Task Manager before opening the app window.",
                "MainWindow",
            )
        )
        v.addWidget(self._w.start_for_browser_check)

        browser_row = QHBoxLayout()
        browser_row.addWidget(QLabel(tr("Browser extension (Chrome, Edge, Brave, Firefox):", "MainWindow")), 1)
        self._w.browser_install_btn = QPushButton(tr("Set up browser integration", "MainWindow"))
        self._w.browser_install_btn.clicked.connect(self._w._install_browser_integration)
        browser_row.addWidget(self._w.browser_install_btn)
        v.addLayout(browser_row)

        v.addWidget(self._w._build_associations_row())

        watch_row = QHBoxLayout()
        self._w.watch_folder_check = QCheckBox(tr("Watch folder for link files (.txt/.url/.list):", "MainWindow"))
        self._w.watch_folder_check.toggled.connect(self._w._on_watch_folder_toggled)
        watch_row.addWidget(self._w.watch_folder_check)
        self._w.watch_folder_edit = QLineEdit()
        self._w.watch_folder_edit.setEnabled(False)
        # React to the path changing, regardless of how it changed:
        # typing, pasting, or Browse. Before this, the timer was only
        # started from the checkbox's toggled handler, so the "check
        # the box, then Browse to pick a folder" flow left the timer
        # stopped with the checkbox on and a valid path set - the
        # feature looked enabled but did nothing.
        self._w.watch_folder_edit.textChanged.connect(self._w._on_watch_folder_path_changed)
        watch_row.addWidget(self._w.watch_folder_edit, 1)
        self._w.watch_folder_browse_btn = QPushButton(tr("Browse...", "MainWindow"))
        self._w.watch_folder_browse_btn.setEnabled(False)
        self._w.watch_folder_browse_btn.clicked.connect(self._w._browse_watch_folder)
        watch_row.addWidget(self._w.watch_folder_browse_btn)
        v.addLayout(watch_row)

        ignored_btn = QPushButton(tr("Ignored links...", "MainWindow"))
        ignored_btn.setProperty("variant", "text")
        ignored_btn.setToolTip(
            tr("Manage links that clipboard watching / the watch folder should never auto-add", "MainWindow")
        )
        ignored_btn.clicked.connect(self._w._manage_ignored_links)
        v.addWidget(ignored_btn, 0, Qt.AlignLeft)

        # After each finished download: rules (convert / remux / move),
        # then an optional program. Both skip private downloads.
        rules_row = QHBoxLayout()
        self._w.post_rules_btn = QPushButton(tr("After-download rules...", "MainWindow"))
        self._w.post_rules_btn.setToolTip(
            tr("Convert audio, change the container or move files automatically when a download finishes", "MainWindow")
        )
        self._w.post_rules_btn.clicked.connect(self._w._open_post_rules)
        rules_row.addWidget(self._w.post_rules_btn)
        self._w.post_rules_label = QLabel("")
        self._w.post_rules_label.setProperty("role", "muted")
        rules_row.addWidget(self._w.post_rules_label, 1)
        v.addLayout(rules_row)

        subs_row = QHBoxLayout()
        self._w.subscriptions_btn = QPushButton(tr("Subscriptions...", "MainWindow"))
        self._w.subscriptions_btn.setToolTip(
            tr("Watch channels or playlists and be told (or auto-queue) when new videos appear", "MainWindow")
        )
        self._w.subscriptions_btn.clicked.connect(lambda: self._w._open_subscriptions())
        subs_row.addWidget(self._w.subscriptions_btn)
        subs_row.addStretch(1)
        v.addLayout(subs_row)

        command_row = QHBoxLayout()
        command_row.addWidget(QLabel(tr("Run a program after each download:", "MainWindow")))
        self._w.post_download_command_edit = QLineEdit(self._w.settings.get("post_download_command", ""))
        self._w.post_download_command_edit.setPlaceholderText(tr("e.g. mytool --input {file}", "MainWindow"))
        self._w.post_download_command_edit.editingFinished.connect(self._w._on_post_command_edited)
        command_row.addWidget(self._w.post_download_command_edit, 1)
        v.addLayout(command_row)
        command_hint = QLabel(
            tr(
                "{file} becomes the finished file's path. The program runs without a shell. "
                "Only use programs you trust. Private downloads never run it.",
                "MainWindow",
            )
        )
        command_hint.setWordWrap(True)
        command_hint.setProperty("role", "muted")
        v.addWidget(command_hint)
        from ui.window.cloud_settings import CloudUploadSettings

        self._w.cloud_settings = CloudUploadSettings(self._w)
        v.addWidget(self._w.cloud_settings)
        self._w._refresh_rules_summary()

        # Item 43: metered-connection hold. The checkbox is disabled
        # when the OS backend doesn't support the Metered feature, so
        # the user can see why the toggle does nothing.
        self._w.pause_on_metered_check = QCheckBox(
            tr(
                "Pause the queue on metered connections (cellular, Wi-Fi hotspot)",
                "MainWindow",
            )
        )
        self._w.pause_on_metered_check.setToolTip(
            tr(
                "Uses the operating system's metered-connection flag. When the "
                "network becomes metered while downloads are running, the queue "
                "is held until the connection is no longer metered or you click "
                "Resume All.",
                "MainWindow",
            )
        )
        self._w.pause_on_metered_check.setAccessibleName(
            tr("Pause the queue on metered connections", "MainWindow"),
        )
        self._w.pause_on_metered_check.toggled.connect(self._w._on_pause_on_metered_toggled)
        self._w.pause_on_metered_check.setEnabled(self._w._qnetinfo is not None)
        v.addWidget(self._w.pause_on_metered_check)
        self._w.pause_on_battery_check = QCheckBox(tr("Pause the queue while running on battery power", "MainWindow"))
        self._w.pause_on_battery_check.setToolTip(
            tr(
                "Holds the queue while this computer is unplugged and starts it again when plugged in. "
                "Resume All overrides it.",
                "MainWindow",
            )
        )
        self._w.pause_on_battery_check.toggled.connect(self._w._on_pause_on_battery_toggled)
        v.addWidget(self._w.pause_on_battery_check)

        # Close-button behavior. Three options instead of the old
        # on/off checkbox, because "always hide" surprises users who
        # expected the X button to quit when nothing was downloading.
        close_box = QGroupBox(tr("When the X button is clicked", "MainWindow"))
        close_layout = QVBoxLayout(close_box)
        self._w.close_behavior_combo = QComboBox()
        self._w.close_behavior_combo.addItem(
            tr("Always minimize to tray", "MainWindow"),
            "tray_always",
        )
        self._w.close_behavior_combo.addItem(
            tr(
                "Minimize to tray only while downloads are running",
                "MainWindow",
            ),
            "tray_if_active",
        )
        self._w.close_behavior_combo.addItem(
            tr("Always quit the app", "MainWindow"),
            "quit",
        )
        self._w.close_behavior_combo.setAccessibleName(
            tr("Close button behavior", "MainWindow"),
        )
        idx = self._w.close_behavior_combo.findData(
            self._w.settings.get("close_behavior", "tray_always"),
        )
        self._w.close_behavior_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._w.close_behavior_combo.currentIndexChanged.connect(self._w._on_close_behavior_changed)
        close_layout.addWidget(self._w.close_behavior_combo)
        close_layout.addWidget(
            _muted(
                tr(
                    '"Only while downloads are running" hides the app to the '
                    "tray so queued downloads keep going, and quits normally "
                    "when the queue is empty. Use File \u2192 Exit or the tray "
                    "menu's Exit to quit at any time regardless of this setting.",
                    "MainWindow",
                )
            )
        )
        v.addWidget(close_box)

        # Phase 7 item 11: optional webhook notification.
        webhook_box = QGroupBox(tr("Webhook notifications", "MainWindow"))
        webhook_layout = QVBoxLayout(webhook_box)
        webhook_layout.addWidget(
            _muted(
                tr(
                    "POST a small JSON payload to a URL on selected events. "
                    "HTTPS only. Useful for Discord / Slack / Teams webhooks or "
                    "custom automation. The URL is treated as a secret; it's "
                    "not included in comprehensive exports.",
                    "MainWindow",
                )
            )
        )
        webhook_url_row = QHBoxLayout()
        webhook_url_row.addWidget(QLabel(tr("Webhook URL:", "MainWindow")))
        self._w.webhook_url_edit = QLineEdit(self._w.settings.get("webhook_url", ""))
        self._w.webhook_url_edit.setPlaceholderText("https://...")
        self._w.webhook_url_edit.setAccessibleName(
            tr("Webhook URL", "MainWindow"),
        )
        self._w.webhook_url_edit.textChanged.connect(self._w._on_webhook_url_changed)
        webhook_url_row.addWidget(self._w.webhook_url_edit, 1)
        webhook_layout.addLayout(webhook_url_row)

        self._w._webhook_event_checks = {}
        for event_key, event_label in (
            ("per_download", tr("Each completed download", "MainWindow")),
            ("queue_complete", tr("Queue completes successfully", "MainWindow")),
            ("queue_failed", tr("A download fails", "MainWindow")),
        ):
            check = QCheckBox(event_label)
            check.setChecked(event_key in (self._w.settings.get("webhook_events") or []))
            check.toggled.connect(self._w._on_webhook_events_changed)
            self._w._webhook_event_checks[event_key] = check
            webhook_layout.addWidget(check)
        v.addWidget(webhook_box)

        # Phase 5 item 8: completion action (sleep / shutdown) with
        # optional countdown. Only activates once the user picks a
        # non-none action; defaults to none so no accidental
        # power-off. The countdown is cancellable from the Download
        # page's banner.
        completion_row = QHBoxLayout()
        completion_row.addWidget(QLabel(tr("When the queue finishes:", "MainWindow")))
        self._w.completion_action_combo = QComboBox()
        self._w.completion_action_combo.addItem(tr("Do nothing", "MainWindow"), "none")
        self._w.completion_action_combo.addItem(tr("Sleep", "MainWindow"), "sleep")
        self._w.completion_action_combo.addItem(tr("Shut down", "MainWindow"), "shutdown")
        idx = self._w.completion_action_combo.findData(
            self._w.settings.get("completion_action", "none"),
        )
        self._w.completion_action_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._w.completion_action_combo.currentIndexChanged.connect(self._w._on_completion_action_changed)
        completion_row.addWidget(self._w.completion_action_combo)
        completion_row.addWidget(QLabel(tr("after", "MainWindow")))
        self._w.completion_delay_spin = QSpinBox()
        self._w.completion_delay_spin.setRange(10, 600)
        try:
            _delay = int(self._w.settings.get("completion_action_delay_seconds", 60) or 60)
        except (TypeError, ValueError):
            _delay = 60
        self._w.completion_delay_spin.setValue(_delay)
        self._w.completion_delay_spin.setSuffix(tr(" s", "MainWindow"))
        self._w.completion_delay_spin.valueChanged.connect(self._w._on_completion_delay_changed)
        completion_row.addWidget(self._w.completion_delay_spin)
        completion_row.addStretch(1)
        v.addLayout(completion_row)

        return box

    def _build_status_bar(self) -> None:
        self._w.statusBar().showMessage(tr("Ready", "MainWindow"))
        self._w._queue_status_label = QLabel("")
        self._w.statusBar().addPermanentWidget(self._w._queue_status_label)
        self._w.queue_manager.summary_changed.connect(self._w._update_queue_status_label)
        self._w.queue_manager.summary_changed.connect(self._w._refresh_nav_badge)
        self._w._update_queue_status_label()
        self._w._refresh_nav_badge()
        self._w._torrent_poll_timer = QTimer(self._w)
        self._w._torrent_poll_timer.setInterval(3000)
        self._w._torrent_poll_timer.timeout.connect(self._w._poll_torrent_activity)
        self._w._torrent_poll_timer.start()

    def _torrent_activity(self) -> dict:
        try:
            from core.downloads import torrent as torrent_core

            return torrent_core.hub().activity()
        except Exception:  # noqa: BLE001
            return {"active": 0, "queued": 0, "paused": 0, "seeding": 0}

    def _poll_torrent_activity(self) -> None:
        """Torrents change on their own clock, so the status bar and tray are refreshed when their counts change."""
        counts = self._w._torrent_activity()
        if counts != getattr(self._w, "_last_torrent_counts", None):
            self._w._last_torrent_counts = counts
            self._w._refresh_nav_badge()
            self._w._update_queue_status_label()
            self._w._refresh_tray_state()

    def _update_queue_status_label(self) -> None:
        torrents = self._w._torrent_activity()
        active = self._w.queue_manager.active_count + torrents["active"]
        queued = len(self._w.queue_manager.pending_ids) + torrents["queued"]
        paused = self._w.queue_manager.queue_paused
        battery = self._w.queue_manager.battery_hold
        metered = self._w.queue_manager.metered_hold
        # Item 43: metered-connection hold shows a persistent banner
        # with a one-click override. Guarded on _banner_host existing
        # because this method is called from __init__ before
        # _build_ui runs; the flag is only ever True after startup.
        if hasattr(self._w, "_banner_host"):
            if metered and "metered_hold" not in self._w._banners:
                self._w._show_banner(
                    "metered_hold",
                    "warning",
                    tr(
                        "The queue is on hold because this connection is metered.",
                        "MainWindow",
                    ),
                    tr("Resume anyway", "MainWindow"),
                    lambda: self._w.queue_manager.set_metered_hold(False),
                )
            elif not metered and "metered_hold" in self._w._banners:
                self._w._dismiss_banner("metered_hold")
        # #27: colour-blind-safe glyph prefix on the status-bar
        # text. The state is already distinguishable by reading the
        # words, but the glyph makes it visible at a glance and
        # consistent with the glyphs the queue cards, history cards
        # and tray already use (○ ▼ ⏸ ✓ ✗ ✕).
        held_reason = (
            tr("\u23f3 Queue held (metered)", "MainWindow")
            if metered
            else tr("\U0001f50b Queue held (on battery)", "MainWindow")
            if battery
            else tr("\u23f8 Queue paused", "MainWindow")
        )
        held = paused or metered or battery
        if held and (active or queued):
            self._w._queue_status_label.setText(
                tr("{reason} \u2022 {active} active \u2022 {queued} queued", "MainWindow").format(
                    reason=held_reason,
                    active=active,
                    queued=queued,
                )
            )
        elif held:
            # Held-but-empty: this is the case the tray used to strand
            # the user in. Show the state explicitly so Pause All
            # doesn't look like a no-op.
            self._w._queue_status_label.setText(held_reason)
        elif active or queued:
            self._w._queue_status_label.setText(
                tr("\u25bc {active} active \u2022 {queued} queued", "MainWindow").format(active=active, queued=queued)
            )
        else:
            self._w._queue_status_label.setText("")

    def _on_queue_paused_changed(self, paused: bool) -> None:
        """React to the whole-queue hold flag going up or down.

        Shows or hides a persistent banner on the Download page with a
        one-click Resume All. The banner is the primary user-facing
        surface for the hold state - the status bar's short text and
        the tray tooltip are secondary. Without this, the only way to
        discover that a new link is being held was to notice that it
        never progressed, which was the exact bug.

        Guarded on _banner_host existing because this signal is
        connected during __init__ *before* _build_ui runs. Nothing
        actually emits queue_paused_changed until a user clicks Pause
        All, so in practice the host is always there - the guard is
        just insurance against a future caller that fires the signal
        earlier in the lifecycle."""
        if not hasattr(self._w, "_banner_host"):
            return
        if paused:
            self._w._show_banner(
                "queue_paused",
                "info",
                tr(
                    "The queue is paused. New downloads will stay queued until you resume it.",
                    "MainWindow",
                ),
                tr("Resume All", "MainWindow"),
                self._w.queue_manager.resume_all,
            )
        else:
            self._w._dismiss_banner("queue_paused")
        self._w._update_queue_status_label()
        self._w._refresh_tray_state()

    def _wipe_private_session(self) -> None:
        """PART 2: one-click wipe of session-scoped data when private
        mode is active.

        Deliberately narrow: only stores that can carry a private
        title, URL, or thumbnail from this session — the developer
        log, the URL box, and the two in-memory caches. History,
        settings, and cookie profiles are NOT cleared; private
        downloads are already excluded from history at completion
        time, and the remaining stores are managed by their own
        dialogs — wiping them from a top-bar button would be too
        destructive.
        """
        cleared: list = []
        try:
            if self._w.log_box.toPlainText().strip():
                self._w.log_box.clear()
                cleared.append(tr("developer log", "MainWindow"))
        except RuntimeError:
            pass
        if self._w._url_cache:
            self._w._url_cache.clear()
            cleared.append(tr("cached link data", "MainWindow"))
        # N4: fetches already in flight belong to the wiped session; bump
        # the epoch so their results are ignored instead of refilling the cache.
        self._w._thumbnail_epoch += 1
        self._w._thumbnail_pending.clear()
        if self._w._thumbnail_cache:
            self._w._thumbnail_cache.clear()
            cleared.append(tr("cached thumbnails", "MainWindow"))
        if self._w.url_text.toPlainText().strip():
            self._w.url_text.clear()
            cleared.append(tr("URL box", "MainWindow"))
        if cleared:
            self._w._toast(
                tr("Wiped: {what}.", "MainWindow").format(what=", ".join(cleared)),
                "success",
            )
        else:
            self._w._toast(tr("Nothing to wipe.", "MainWindow"), "info")
