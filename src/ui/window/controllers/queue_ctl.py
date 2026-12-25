"""QueueMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    APP_NAME,
    APP_UPDATE_CHANNELS,
    MAX_CONCURRENT_DOWNLOADS_CAP,
    MIN_CONCURRENT_DOWNLOADS,
    __version__,
    logger,
    save_settings,
    tr,
)
from ui.dialogs.dialogs import (
    show_about_dialog,
)
from ui.window.main_support import _muted


class QueueController:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def __init__(self, window):
        self._w = window

    def _maybe_auto_queue_subscription(self) -> None:
        pending = self._w._sub_auto_queue
        if not pending:
            return
        sub_id, deadline = pending
        if time.time() > deadline:
            self._w._sub_auto_queue = None
            return
        if self._w._checking_count > 0 or not self._w.video_tabs:
            return
        self._w._sub_auto_queue = None
        sub = self._w._find_subscription(sub_id)
        if sub is not None:
            count = len(sub["pending"])
            sub["pending"] = []
            self._w._save_subscriptions()
            self._w._toast(tr("Adding {n} new video(s) from {name}", "MainWindow").format(n=count, name=sub["name"]))
        self._w._add_all_to_queue()

    def _save_settings_now(self) -> None:
        """Write settings immediately (they are otherwise saved on exit), so
        a rule or command you just set isn't lost if the app crashes."""
        try:
            save_settings(self._w._current_settings_dict())
        except Exception as error:  # noqa: BLE001
            logger.warning(f"Could not save settings: {error}")

    def _refresh_rules_summary(self) -> None:
        rules = self._w.settings.get("post_download_rules") or []
        active = sum(1 for r in rules if isinstance(r, dict) and r.get("enabled", True))
        self._w.post_rules_label.setText(
            tr("{active} of {total} rule(s) on", "MainWindow").format(active=active, total=len(rules))
            if rules
            else tr("No rules yet", "MainWindow")
        )

    def _open_post_rules(self) -> None:
        from ui.dialogs.dialogs import PostRulesDialog

        dialog = PostRulesDialog(self._w.settings.get("post_download_rules") or [], self._w)
        if dialog.exec():
            self._w.settings["post_download_rules"] = dialog.rules()
            self._w._refresh_rules_summary()
            self._w._save_settings_now()

    def _on_post_command_edited(self) -> None:
        text = self._w.post_download_command_edit.text().strip()
        if text != (self._w.settings.get("post_download_command") or ""):
            self._w.settings["post_download_command"] = text
            self._w._save_settings_now()

    def _next_settings_search_hit(self) -> None:
        hits = getattr(self._w, "_settings_search_hits", [])
        if not hits:
            return
        rows = [self._w._settings_category_rows[h] for h in hits]
        current = self._w.settings_tabs.currentIndex()
        later = [r for r in rows if r > current]
        self._w.settings_tabs.setCurrentIndex(later[0] if later else rows[0])

    def _show_settings_category(self, name: str) -> None:
        """Select a settings tab by its translated category name. Kept
        because _show_developer_log and the AdvancedOptions dialog's
        "Open diagnostics and logs" button both call it."""
        row = self._w._settings_category_rows.get(name)
        if row is not None and hasattr(self._w, "settings_tabs"):
            self._w.settings_tabs.setCurrentIndex(row)

    def _settings_page(self, title: str) -> tuple:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        page = QWidget()
        page.setObjectName("pageRoot")
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(self._w._page_header(title))
        return scroll, layout

    def _build_general_settings(self) -> QWidget:
        """Phase 5: the General page used to be a single "Settings files"
        box with three buttons and nothing else. It now also carries the
        app info (About / Shortcuts) and every update-related control -
        which used to only be reachable from the Help menu."""
        scroll, layout = self._w._settings_page(tr("General", "SettingsNavigation"))

        # -- Application ------------------------------------------------
        app_box = QGroupBox(tr("Application", "MainWindow"))
        app_content = QVBoxLayout(app_box)
        app_content.addWidget(QLabel(f"{APP_NAME} {__version__}"))
        app_content.addWidget(
            _muted(
                tr(
                    "A yt-dlp-powered downloader for video and audio.",
                    "MainWindow",
                )
            )
        )
        app_row = QHBoxLayout()
        about_btn = QPushButton(tr("About...", "MainWindow"))
        about_btn.clicked.connect(lambda: show_about_dialog(self._w))
        app_row.addWidget(about_btn)
        shortcuts_btn = QPushButton(tr("Keyboard shortcuts...", "MainWindow"))
        shortcuts_btn.clicked.connect(self._w._edit_shortcuts)
        app_row.addWidget(shortcuts_btn)
        app_row.addStretch(1)
        app_content.addLayout(app_row)
        layout.addWidget(app_box)

        # -- Updates ----------------------------------------------------
        update_box = QGroupBox(tr("Updates", "MainWindow"))
        update_content = QVBoxLayout(update_box)

        # Two-way binding with the QActions that drive the Help menu, so
        # toggling either control updates the other.
        self._w._general_auto_ytdlp_check = QCheckBox(
            tr("Auto-check for yt-dlp updates daily", "MainWindow"),
        )
        self._w._general_auto_ytdlp_check.setChecked(self._w._auto_update_action.isChecked())
        self._w._general_auto_ytdlp_check.toggled.connect(self._w._auto_update_action.setChecked)
        self._w._auto_update_action.toggled.connect(self._w._general_auto_ytdlp_check.setChecked)
        update_content.addWidget(self._w._general_auto_ytdlp_check)

        self._w._general_auto_app_check = QCheckBox(
            tr("Auto-check for app updates daily", "MainWindow"),
        )
        self._w._general_auto_app_check.setChecked(self._w._auto_app_update_action.isChecked())
        self._w._general_auto_app_check.toggled.connect(self._w._auto_app_update_action.setChecked)
        self._w._auto_app_update_action.toggled.connect(self._w._general_auto_app_check.setChecked)
        update_content.addWidget(self._w._general_auto_app_check)

        channel_row = QHBoxLayout()
        channel_row.addWidget(QLabel(tr("Update channel:", "MainWindow")))
        self._w._general_channel_combo = QComboBox()
        for channel in APP_UPDATE_CHANNELS:
            self._w._general_channel_combo.addItem(channel)
        self._w._general_channel_combo.setCurrentText(self._w.settings.get("app_update_channel", "Stable"))
        self._w._general_channel_combo.currentTextChanged.connect(self._w._on_app_update_channel_changed)
        channel_row.addWidget(self._w._general_channel_combo)
        channel_row.addStretch(1)
        update_content.addLayout(channel_row)

        check_row = QHBoxLayout()
        check_ytdlp_btn = QPushButton(tr("Check for yt-dlp updates now", "MainWindow"))
        check_ytdlp_btn.clicked.connect(lambda: self._w._check_ytdlp_update(silent=False))
        check_row.addWidget(check_ytdlp_btn)
        check_app_btn = QPushButton(tr("Check for app updates now", "MainWindow"))
        check_app_btn.clicked.connect(lambda: self._w._check_app_update(silent=False))
        check_row.addWidget(check_app_btn)
        check_row.addStretch(1)
        update_content.addLayout(check_row)
        layout.addWidget(update_box)

        # -- Settings files ---------------------------------------------
        actions = QGroupBox(tr("Settings files", "MainWindow"))
        actions_row = QHBoxLayout(actions)
        for label, callback in (
            (tr("Import...", "MainWindow"), self._w._import_settings),
            (tr("Export...", "MainWindow"), self._w._export_settings),
            (tr("Restore backup...", "MainWindow"), self._w._restore_settings_backup),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions_row.addWidget(button)
        layout.addWidget(actions)

        layout.addStretch(1)
        return scroll

    def _build_safety_settings_group(self) -> QGroupBox:
        """Free-disk reserve, repeat handling and site rules. The controls mirror
        the ones in the options panel, which stays the single source of truth."""
        panel = self._w.options_panel
        group = QGroupBox(tr("Duplicates, disk space and sites", "MainWindow"))
        grid = QGridLayout(group)
        grid.addWidget(QLabel(tr("Keep this much disk free (MB)", "MainWindow")), 0, 0)
        spin = QSpinBox()
        spin.setRange(0, 10_000_000)
        spin.setSingleStep(100)
        spin.setSpecialValueText(tr("Off", "MainWindow"))
        spin.setValue(panel.min_free_space_spin.value())
        spin.setToolTip(panel.min_free_space_spin.toolTip())
        spin.setAccessibleName(tr("Disk space to keep free in MB", "MainWindow"))
        spin.valueChanged.connect(panel.min_free_space_spin.setValue)
        panel.min_free_space_spin.valueChanged.connect(spin.setValue)
        grid.addWidget(spin, 0, 1)
        grid.addWidget(QLabel(tr("When a link is already known", "MainWindow")), 1, 0)
        combo = QComboBox()
        for index in range(panel.duplicate_action_combo.count()):
            combo.addItem(panel.duplicate_action_combo.itemText(index), panel.duplicate_action_combo.itemData(index))
        combo.setCurrentIndex(panel.duplicate_action_combo.currentIndex())
        combo.setAccessibleName(tr("What to do with a link already in the queue or history", "MainWindow"))
        combo.currentIndexChanged.connect(panel.duplicate_action_combo.setCurrentIndex)
        panel.duplicate_action_combo.currentIndexChanged.connect(combo.setCurrentIndex)
        grid.addWidget(combo, 1, 1)
        rules = QPushButton(tr("Site rules...", "MainWindow"))
        rules.setToolTip(tr("A folder, queue, priority, speed limit and scan choice per site", "MainWindow"))
        rules.clicked.connect(self._w._open_site_rules_dialog)
        grid.addWidget(rules, 2, 0)
        profiles = QPushButton(tr("Site profiles...", "MainWindow"))
        profiles.clicked.connect(self._w._open_site_profiles_dialog)
        grid.addWidget(profiles, 2, 1)
        grid.setColumnStretch(1, 1)
        self._w.settings_min_free_spin = spin
        self._w.settings_duplicate_combo = combo
        return group

    def _build_download_settings(self) -> QWidget:
        scroll, layout = self._w._settings_page(tr("Downloads", "SettingsNavigation"))
        destination = QGroupBox(tr("Default destination", "MainWindow"))
        destination_row = QHBoxLayout(destination)
        self._w.settings_folder_edit = QLineEdit(self._w.folder_edit.text())
        self._w.settings_folder_edit.textChanged.connect(self._w.folder_edit.setText)
        self._w.folder_edit.textChanged.connect(self._w.settings_folder_edit.setText)
        destination_row.addWidget(self._w.settings_folder_edit, 1)
        browse = QPushButton(tr("Browse...", "MainWindow"))
        browse.clicked.connect(self._w._browse_settings_folder)
        destination_row.addWidget(browse)
        layout.addWidget(destination)
        layout.addWidget(self._w._build_safety_settings_group())

        # Phase 5 item 7: folder names for the "By type" organization
        # mode. Only takes effect when "Organize downloads" is set to
        # "By type (Videos/Audio)" in Advanced options → Files; the
        # hint text spells that out so it isn't confusing.
        type_folders = QGroupBox(
            tr('Folder names for "By type" organization', "MainWindow"),
        )
        tf_layout = QHBoxLayout(type_folders)
        tf_layout.addWidget(QLabel(tr("Video folder:", "MainWindow")))
        self._w.settings_video_folder_edit = QLineEdit(
            self._w.settings.get("video_folder_name", "Videos"),
        )
        self._w.settings_video_folder_edit.setFixedWidth(140)
        self._w.settings_video_folder_edit.textChanged.connect(
            lambda text: self._w.settings.__setitem__("video_folder_name", text)
        )
        tf_layout.addWidget(self._w.settings_video_folder_edit)
        tf_layout.addSpacing(12)
        tf_layout.addWidget(QLabel(tr("Audio folder:", "MainWindow")))
        self._w.settings_audio_folder_edit = QLineEdit(
            self._w.settings.get("audio_folder_name", "Audio"),
        )
        self._w.settings_audio_folder_edit.setFixedWidth(140)
        self._w.settings_audio_folder_edit.textChanged.connect(
            lambda text: self._w.settings.__setitem__("audio_folder_name", text)
        )
        tf_layout.addWidget(self._w.settings_audio_folder_edit)
        tf_layout.addStretch(1)
        layout.addWidget(type_folders)
        layout.addWidget(
            _muted(
                tr(
                    'Only used when "Organize downloads" is set to '
                    '"By type (Videos/Audio)" in Advanced options → Files.',
                    "MainWindow",
                ),
            )
        )

        stale = QGroupBox(tr("Stale partial files", "MainWindow"))
        stale_layout = QVBoxLayout(stale)
        self._w.settings_auto_clean_check = QCheckBox(
            tr("Clean up stale partial files automatically when the app starts", "MainWindow")
        )
        self._w.settings_auto_clean_check.setChecked(bool(self._w.settings.get("auto_clean_stale_partials", False)))
        self._w.settings_auto_clean_check.toggled.connect(
            lambda on: self._w.settings.__setitem__("auto_clean_stale_partials", bool(on))
        )
        self._w.settings_auto_clean_days = QComboBox()
        for days in (7, 14, 30, 90):
            self._w.settings_auto_clean_days.addItem(tr("Not touched for {n} days", "MainWindow").format(n=days), days)
        index = self._w.settings_auto_clean_days.findData(int(self._w.settings.get("auto_clean_stale_days", 30)))
        self._w.settings_auto_clean_days.setCurrentIndex(max(0, index))
        self._w.settings_auto_clean_days.setAccessibleName(tr("Age of stale partial files", "MainWindow"))
        self._w.settings_auto_clean_days.currentIndexChanged.connect(
            lambda _i: self._w.settings.__setitem__(
                "auto_clean_stale_days", int(self._w.settings_auto_clean_days.currentData() or 30)
            )
        )
        self._w.settings_auto_clean_action = QComboBox()
        self._w.settings_auto_clean_action.addItem(tr("Move to a _stale folder", "MainWindow"), "stale")
        self._w.settings_auto_clean_action.addItem(tr("Move to the Recycle Bin / Trash", "MainWindow"), "trash")
        self._w.settings_auto_clean_action.setCurrentIndex(
            max(
                0, self._w.settings_auto_clean_action.findData(self._w.settings.get("auto_clean_stale_action", "stale"))
            )
        )
        self._w.settings_auto_clean_action.setAccessibleName(tr("Where stale partial files go", "MainWindow"))
        self._w.settings_auto_clean_action.currentIndexChanged.connect(
            lambda _i: self._w.settings.__setitem__(
                "auto_clean_stale_action", str(self._w.settings_auto_clean_action.currentData() or "stale")
            )
        )
        self._w.settings_auto_clean_daily = QCheckBox(
            tr("Also check once a day while the app stays open", "MainWindow")
        )
        self._w.settings_auto_clean_daily.setChecked(bool(self._w.settings.get("auto_clean_stale_daily", False)))
        self._w.settings_auto_clean_daily.toggled.connect(
            lambda on: self._w.settings.__setitem__("auto_clean_stale_daily", bool(on))
        )
        stale_layout.addWidget(self._w.settings_auto_clean_check)
        stale_layout.addWidget(self._w.settings_auto_clean_days)
        stale_layout.addWidget(self._w.settings_auto_clean_action)
        stale_layout.addWidget(self._w.settings_auto_clean_daily)
        stale_layout.addWidget(
            _muted(
                tr(
                    "Off by default. Files nothing in the queue owns are moved to a _stale folder inside the download "
                    "folder or to the Recycle Bin, never deleted for good. You can also clean up by hand from Tools → Storage.",
                    "MainWindow",
                )
            )
        )
        layout.addWidget(stale)

        # Queue behavior: own spinner here, kept in two-way sync with
        # the Queue page's spinner. The previous code reparented the
        # Queue page's spinner into this group, which left the Queue
        # toolbar with an orphaned "Parallel:" label and made Qt log
        # "widget is already in a layout" warnings whenever either
        # page was shown. Two controls bound to the same state is what
        # the auto-update checkboxes on the General page already do,
        # and it means either page can be opened independently without
        # caring about the other's widget tree.
        concurrency = QGroupBox(tr("Queue behavior", "MainWindow"))
        concurrency_row = QHBoxLayout(concurrency)
        concurrency_row.addWidget(QLabel(tr("Parallel downloads:", "MainWindow")))
        self._w.settings_concurrency_spin = QSpinBox()
        self._w.settings_concurrency_spin.setRange(
            MIN_CONCURRENT_DOWNLOADS,
            MAX_CONCURRENT_DOWNLOADS_CAP,
        )
        self._w.settings_concurrency_spin.setValue(self._w.queue_widget.concurrency_spin.value())
        # The Queue page's spinner is the one wired to
        # QueueManager.set_max_concurrent, so updates flow through it
        # in both directions and the settings page never needs to know
        # about the manager.
        self._w.settings_concurrency_spin.valueChanged.connect(self._w.queue_widget.concurrency_spin.setValue)
        self._w.queue_widget.concurrency_spin.valueChanged.connect(self._w.settings_concurrency_spin.setValue)
        concurrency_row.addWidget(self._w.settings_concurrency_spin)
        concurrency_row.addStretch(1)
        layout.addWidget(concurrency)

        # Scheduled start: own line edit, two-way bound to the Queue
        # page's edit. Same reasoning as the concurrency spinner
        # above - the Queue page's edit is what feeds
        # QueueManager.set_scheduled_start, so its textChanged is the
        # signal that actually changes state.
        schedule = QGroupBox(tr("Scheduled start", "MainWindow"))
        schedule_row = QHBoxLayout(schedule)
        schedule_row.addWidget(QLabel(tr("Start at:", "MainWindow")))
        self._w.settings_schedule_edit = QLineEdit()
        self._w.settings_schedule_edit.setFixedWidth(90)
        self._w.settings_schedule_edit.setPlaceholderText(tr("HH:MM", "MainWindow"))
        self._w.settings_schedule_edit.setToolTip(
            tr(
                "HH:MM (optional) - leave blank to start immediately.\n"
                "Recurring: append 'daily', 'weekdays', 'weekend', or a "
                "comma-separated day list (mon,wed,fri), e.g. '22:00 daily'.",
                "MainWindow",
            )
        )
        self._w.settings_schedule_edit.setText(self._w.queue_widget.scheduled_start_edit.text())
        self._w.settings_schedule_edit.textChanged.connect(self._w.queue_widget.scheduled_start_edit.setText)
        self._w.queue_widget.scheduled_start_edit.textChanged.connect(self._w.settings_schedule_edit.setText)
        # R8: the two-way textChanged above keeps the two fields in
        # sync, but textChanged no longer commits to the manager on
        # the QueueWidget side (see _on_schedule_text_changed). The
        # mirror edit's own editingFinished has to route into the
        # same commit path, otherwise a value typed into the Settings
        # field would sync across visually but never reach the
        # manager. commit_scheduled_start reads whichever field the
        # user last touched - the two are guaranteed equal by the
        # bindings above - so no additional state needs to be carried.
        self._w.settings_schedule_edit.editingFinished.connect(self._w.queue_widget.commit_scheduled_start)
        schedule_row.addWidget(self._w.settings_schedule_edit)
        schedule_row.addWidget(
            _muted(
                tr(
                    "HH:MM (optional) - leave blank to start immediately",
                    "MainWindow",
                )
            )
        )
        schedule_row.addStretch(1)
        layout.addWidget(schedule)

        profiles = QGroupBox(tr("Download profiles", "MainWindow"))
        profiles_row = QHBoxLayout(profiles)
        profiles_row.addWidget(
            _muted(tr("Save and reuse format, processing, and destination choices.", "MainWindow")), 1
        )
        manage = QPushButton(tr("Manage profiles...", "MainWindow"))
        manage.clicked.connect(self._w._manage_download_profiles)
        profiles_row.addWidget(manage)
        advanced = QPushButton(tr("Advanced defaults...", "MainWindow"))
        advanced.clicked.connect(self._w._open_advanced_options)
        profiles_row.addWidget(advanced)
        layout.addWidget(profiles)

        # Item 51: auto-categorisation settings.
        categorization = QGroupBox(
            tr("Auto-categorisation", "MainWindow"),
        )
        cat_layout = QVBoxLayout(categorization)
        self._w.categorize_enabled_check = QCheckBox(
            tr(
                "Sort downloads into category folders (Music, Podcasts, Tutorials, Other)",
                "MainWindow",
            ),
        )
        self._w.categorize_enabled_check.setChecked(
            self._w.settings.get("categorize_enabled", False),
        )
        cat_layout.addWidget(self._w.categorize_enabled_check)
        folder_row = QHBoxLayout()
        self._w._category_folder_edits = {}
        for cat_key, label in (
            ("music", tr("Music:", "MainWindow")),
            ("podcast", tr("Podcasts:", "MainWindow")),
            ("tutorial", tr("Tutorials:", "MainWindow")),
            ("other", tr("Other:", "MainWindow")),
        ):
            folder_row.addWidget(QLabel(label))
            edit = QLineEdit(
                self._w.settings.get(
                    f"category_folder_{cat_key}",
                    "",
                ),
            )
            edit.setFixedWidth(110)
            self._w._category_folder_edits[cat_key] = edit
            folder_row.addWidget(edit)
        folder_row.addStretch(1)
        cat_layout.addLayout(folder_row)
        cat_layout.addWidget(
            _muted(
                tr(
                    "Folder names applied inside the destination folder when categorisation is enabled.",
                    "MainWindow",
                )
            )
        )
        layout.addWidget(categorization)

        # Item 52: per-file-type subfolders.
        aux_box = QGroupBox(
            tr("Auxiliary file folders", "MainWindow"),
        )
        aux_layout = QVBoxLayout(aux_box)
        self._w._aux_subfolder_checks = {}
        for aux_key, label in (
            ("subtitle", tr("Put subtitles in a Subs/ subfolder", "MainWindow")),
            ("thumbnail", tr("Put thumbnails in a Thumbnails/ subfolder", "MainWindow")),
            ("infojson", tr("Put info.json in a Metadata/ subfolder", "MainWindow")),
            ("description", tr("Put .description files in a Metadata/ subfolder", "MainWindow")),
        ):
            check = QCheckBox(label)
            check.setChecked(self._w.settings.get(f"aux_subfolder_{aux_key}", False))
            self._w._aux_subfolder_checks[aux_key] = check
            aux_layout.addWidget(check)
        layout.addWidget(aux_box)

        layout.addStretch(1)
        return scroll

    def _settings_action_page(self, title: str, description: str, actions: list) -> QWidget:
        scroll, layout = self._w._settings_page(title)
        box = QGroupBox(title)
        content = QVBoxLayout(box)
        content.addWidget(_muted(description))
        for label, callback in actions:
            button = QPushButton(label)
            button.clicked.connect(callback)
            content.addWidget(button, 0, Qt.AlignLeft)
        layout.addWidget(box)
        layout.addStretch(1)
        return scroll

    def _build_network_settings(self) -> QWidget:
        return self._w._settings_action_page(
            tr("Network", "SettingsNavigation"),
            tr("Proxy, user-agent, retries, and downloader connections.", "SettingsNavigation"),
            # L13b: pass the stable English ID to _open_advanced_options;
            # the callee translates it under the OptionsPanel context.
            # Passing tr(...) here caused double-translation: caller
            # translated under SettingsNavigation, callee re-translated
            # the result under OptionsPanel — a broken lookup whenever
            # the two contexts translate the same word differently.
            [
                (
                    tr("Open network options...", "SettingsNavigation"),
                    lambda: self._w._open_advanced_options("Network"),
                ),
                # Phase 5 items 1-2 + S3: bandwidth schedule and
                # per-site speed limits. The dialog's own description
                # notes that changes apply to the next download, not
                # to one already running.
                (
                    tr("Bandwidth schedule and per-site limits...", "SettingsNavigation"),
                    self._w._open_bandwidth_schedule_dialog,
                ),
            ],
        )

    def _build_authentication_settings(self) -> QWidget:
        return self._w._settings_action_page(
            tr("Authentication", "SettingsNavigation"),
            tr("Cookie profiles and login options for restricted media.", "SettingsNavigation"),
            [
                (tr("Manage cookie profiles...", "SettingsNavigation"), self._w._open_cookie_profiles_dialog),
                # L13b: stable English ID, not tr() output.
                (
                    tr("Open authentication options...", "SettingsNavigation"),
                    lambda: self._w._open_advanced_options("Authentication"),
                ),
            ],
        )

    def _build_appearance_settings(self) -> QWidget:
        scroll, layout = self._w._settings_page(tr("Appearance", "SettingsNavigation"))
        layout.addWidget(self._w._build_appearance_box())
        layout.addStretch(1)
        return scroll

    def _build_automation_settings(self) -> QWidget:
        scroll, layout = self._w._settings_page(tr("Automation", "SettingsNavigation"))
        layout.addWidget(self._w._build_automation_box())
        layout.addStretch(1)
        return scroll

    def _build_notifications_settings(self) -> QWidget:
        """Own checkboxes here, two-way bound to the Queue page's.

        The previous code reparented `queue_widget.notify_settings_widget`
        into this page, which left the Queue page's notification block
        empty and made Qt log "widget is already in a layout" warnings.
        Two independent control sets that share state is what the
        General page's auto-update checkboxes do; the pattern is the
        same and it means neither page's layout has to know about the
        other's widget tree.

        The "only when all done" checkbox is only meaningful when its
        parent "notify on complete" is on. The Queue page keeps that
        enablement in sync via `_on_notify_settings_changed`, and this
        page mirrors it by connecting to the same toggled signal -
        `setEnabled` takes a bool, which is exactly what toggled
        emits, so the two stay in lockstep without a custom slot."""
        scroll, layout = self._w._settings_page(tr("Notifications", "SettingsNavigation"))
        box = QGroupBox(tr("Completion notifications", "MainWindow"))
        content = QVBoxLayout(box)

        self._w.settings_notify_on_complete_check = QCheckBox(
            tr("Notify when a download completes", "MainWindow"),
        )
        self._w.settings_notify_on_complete_check.setChecked(self._w.queue_widget.notify_on_complete_check.isChecked())
        self._w.settings_notify_on_complete_check.toggled.connect(
            self._w.queue_widget.notify_on_complete_check.setChecked
        )
        self._w.queue_widget.notify_on_complete_check.toggled.connect(
            self._w.settings_notify_on_complete_check.setChecked
        )
        content.addWidget(self._w.settings_notify_on_complete_check)

        self._w.settings_notify_all_done_check = QCheckBox(
            tr("Only notify once, when the whole queue finishes", "MainWindow"),
        )
        self._w.settings_notify_all_done_check.setChecked(self._w.queue_widget.notify_all_done_check.isChecked())
        self._w.settings_notify_all_done_check.setEnabled(self._w.queue_widget.notify_all_done_check.isEnabled())
        self._w.settings_notify_all_done_check.toggled.connect(self._w.queue_widget.notify_all_done_check.setChecked)
        self._w.queue_widget.notify_all_done_check.toggled.connect(self._w.settings_notify_all_done_check.setChecked)
        # Mirror the Queue page's enablement rule: the "only when all
        # done" checkbox is only meaningful when its parent is on.
        self._w.queue_widget.notify_on_complete_check.toggled.connect(self._w.settings_notify_all_done_check.setEnabled)
        content.addWidget(self._w.settings_notify_all_done_check)

        layout.addWidget(box)
        layout.addStretch(1)
        return scroll

    def _build_privacy_settings(self) -> QWidget:
        scroll, layout = self._w._settings_page(tr("Privacy", "SettingsNavigation"))
        box = QGroupBox(tr("Private downloads", "MainWindow"))
        content = QVBoxLayout(box)
        self._w.private_mode_settings_check = QCheckBox(
            tr("Exclude new downloads from history and statistics", "MainWindow")
        )
        self._w.private_mode_settings_check.setChecked(self._w.private_mode_check.isChecked())
        self._w.private_mode_settings_check.toggled.connect(self._w.private_mode_check.setChecked)
        self._w.private_mode_check.toggled.connect(self._w.private_mode_settings_check.setChecked)
        content.addWidget(self._w.private_mode_settings_check)
        layout.addWidget(box)
        layout.addStretch(1)
        return scroll

    def _build_dependencies_settings(self) -> QWidget:
        return self._w._settings_action_page(
            tr("Diagnostics Center", "SettingsNavigation"),
            tr("Test connectivity, authentication, tools, and the destination folder.", "SettingsNavigation"),
            [(tr("Open Diagnostics Center...", "SettingsNavigation"), self._w._manual_dependency_check)],
        )

    def _build_developer_settings(self) -> QWidget:
        scroll, layout = self._w._settings_page(tr("Developer", "SettingsNavigation"))
        layout.addWidget(self._w._build_log_box())
        layout.addStretch(1)
        return scroll
