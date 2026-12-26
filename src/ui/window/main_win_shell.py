"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.shell; this mixin forwards to it."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QIcon,
    QPainter,
    QPixmap,
)

from core.base import (
    APP_NAME,
    SPEED_LIMIT_OPTIONS,
    __version__,
    load_ignored_urls,
    load_settings,
    load_subscriptions,
    load_url_rules,
    tr,
)
from core.downloads.queue_manager import QueueManager
from ui.pages.panels import OptionsPanel, VideoTabWidget
from ui.queue_view.lists import LinkCard
from ui.system.tools import AppearanceManager
from ui.toolkit import kit as ui_kit
from ui.window.controllers.shell import ShellController
from ui.window.main_support import MIN_WINDOW_SIZE, _find_app_icon_path


class ShellMixin:
    def paintEvent(self, event) -> None:  # noqa: N802
        """With a window material the window is translucent and its children are transparent, so nothing
        cleared the pixels of whatever was drawn before (doubled menu text, old pages showing through).
        Clearing the dirty area first leaves the backdrop and fresh children only."""
        if self.testAttribute(Qt.WA_TranslucentBackground):
            painter = QPainter(self)
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(event.rect(), Qt.transparent)
            painter.end()
        super().paintEvent(event)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(*self._initial_window_size())
        self.setMinimumSize(*MIN_WINDOW_SIZE)
        self.setAcceptDrops(True)
        # Every child dialog inherits this icon through Qt's default,
        # but setting it on the main window makes the assignment
        # explicit and works even when DownloaderWindow is created
        # outside main() (tests, ui_screenshot.py).
        _window_icon_path = _find_app_icon_path()
        if _window_icon_path is not None:
            self.setWindowIcon(QIcon(str(_window_icon_path)))
        self.settings = load_settings()
        self.dark_mode: bool = self.settings.get("dark_mode", False)
        self.theme_mode: str = self.settings.get("theme_mode", "manual")
        self.appearance = AppearanceManager(self)
        self.appearance.install()

        # PART 2: capture the crash flag *before* main.py marks the new
        # session active, so the "previous session ended unexpectedly"
        # dialog can fire once. The scheduled call below delays the
        # dialog until the window has actually painted.
        from core.base import session_crashed_last_time

        self._previous_crash_timestamp = session_crashed_last_time()

        # Tool-card icon labels, tracked so they can be re-tinted when
        # the theme flips. Populated lazily by _build_tool_card.
        self._tool_card_icons: list = []

        self._url_cache: dict[str, tuple] = {}
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._scan_urls)

        self.video_tabs: dict[str, VideoTabWidget] = {}
        # Phase 3: per-URL card widgets, keyed by URL. The tab is the
        # state holder (check_result, format selection); the card is
        # the visible summary.
        self._link_cards: dict[str, LinkCard] = {}
        self._selected_url: str | None = None
        # Thumbnail caches. "pending" prevents a double-fetch on the
        # same URL if the user re-checks a link quickly; the completed
        # QPixmaps live in "_cache" so a re-created card can re-render
        # immediately without another network round trip.
        self._thumbnail_cache: dict[str, QPixmap] = {}
        self._thumbnail_epoch = 0
        self._thumbnail_pending: set = set()

        self._pending_playlist_choices: dict[str, dict] = {}
        self._pending_history_settings: dict[str, dict] = {}
        # Set by _check_thumbnail_embed_compatibility when the user
        # picks "skip embed this batch". Cleared at the end of
        # _add_all_to_queue. See that method for the full flow.
        self._skip_embed_this_batch: bool = False
        # L22: sticky "skip all" / "download all anyway" choice for the
        # current Add-to-Queue operation. Reset at the start of
        # _add_all_to_queue so a single-batch decision doesn't leak into
        # the next one.
        self._bulk_duplicate_choice: str | None = None
        self._checking_count = 0
        self._pending_quality_preset: str | None = None
        self._pre_profile_state: dict | None = None

        self._aria2c_missing_warned = False

        self._last_seen_clipboard = ""
        self._clipboard_timer = QTimer(self)
        self._clipboard_timer.timeout.connect(self._poll_clipboard)

        self._watch_folder_seen: dict[str, float] = {}
        self._watch_folder_timer = QTimer(self)
        self._watch_folder_timer.timeout.connect(self._poll_watch_folder)

        self._ignored_urls: set = set(load_ignored_urls())
        self._url_rules = load_url_rules()

        self._theme_sync_timer = QTimer(self)
        self._theme_sync_timer.timeout.connect(self._sync_theme_with_system)

        # Subscriptions: channels/playlists watched for new uploads. One is
        # checked at a time; the first check runs shortly after startup.
        self.subscriptions = load_subscriptions()
        self._sub_check_running = False
        self._sub_auto_queue = None  # (subscription id, deadline) while waiting on link checks
        self._sub_timer = QTimer(self)
        self._sub_timer.setInterval(10 * 60 * 1000)
        self._sub_timer.timeout.connect(self._check_due_subscriptions)
        self._sub_timer.start()
        QTimer.singleShot(45_000, self._check_due_subscriptions)
        # Fill in length / type for older history so the library filters work.
        QTimer.singleShot(20_000, lambda: self.history_widget.scan_library_facts())

        # L18: coalesce tray-state rebuilds. During a burst of
        # completions, item_changed/summary_changed fire dozens of
        # times per second; each rebuild re-lists the whole queue and
        # regenerates the badge pixmap. A single-shot 200ms timer
        # collapses the storm into one rebuild at the end.
        self._tray_refresh_timer = QTimer(self)
        self._tray_refresh_timer.setSingleShot(True)
        self._tray_refresh_timer.setInterval(200)
        self._tray_refresh_timer.timeout.connect(self._do_refresh_tray_state)

        from ui.system.tools import QueueManagerAdapter, init_scheduler

        self._qt_scheduler = init_scheduler(self)
        self._core_queue_manager = QueueManager(scheduler=self._qt_scheduler)
        self.queue_manager = QueueManagerAdapter(self._core_queue_manager, self)
        # Set on the core manager: the adapter only forwards reads, so a provider assigned to it never reached the queue.
        self._core_queue_manager.verification_rules_provider = self._verification_rules
        self._core_queue_manager.scan_rules_provider = self._scan_rules
        from core.base import load_history as _load_history

        self._core_queue_manager.history_provider = _load_history
        self._core_queue_manager.guard_settings_provider = self._guard_settings
        self.queue_manager.duplicate_skipped.connect(self._on_duplicate_skipped)
        from core.downloads import torrent as _torrent

        _torrent.hub().scan_rules_provider = self._scan_rules
        self.queue_manager.set_post_download_command_provider(lambda: self.settings.get("post_download_command", ""))
        self.queue_manager.set_cloud_upload_provider(
            lambda: (
                bool(self.settings.get("cloud_upload_enabled")),
                self.settings.get("cloud_remote", ""),
                self.settings.get("cloud_upload_mode", "copy"),
            )
        )
        self.queue_manager.set_cloud_site_folders_provider(lambda: self.settings.get("cloud_site_folders", ""))
        self.queue_manager.log.connect(self.log)
        self.queue_manager.notify.connect(self._show_notification)
        self.queue_manager.item_finished.connect(self._on_item_finished)
        # Surface the "whole queue is held" state everywhere it matters:
        # a persistent banner on the Download page so a fresh user
        # understands why their new link isn't starting, the status-bar
        # text, and the tray tooltip / Resume-All enablement. See
        # _on_queue_paused_changed for what each of those does.
        self.queue_manager.queue_paused_changed.connect(self._on_queue_paused_changed)
        # Item 44: low-disk warnings get an actionable toast / banner
        # (see _on_storage_warning) in addition to the generic notify
        # the manager already emits.
        self.queue_manager.storage_warning.connect(self._on_storage_warning)
        # Phase 6: toasts + banners. The toast manager is created here
        # so it exists before any notification can fire; banners are
        # created on demand once _build_download_page has made the host.
        self._toasts = ui_kit.ToastManager(self)
        self._banners: dict[str, ui_kit.Banner] = {}
        self._failed_check_urls: set = set()
        self._tray_icon = None
        self._tray_status_action = None
        self._force_exit = False

        self.options_panel = OptionsPanel()
        self.options_panel.retry_policy_changed.connect(self.queue_manager.set_retry_policy)
        self.options_panel.quality_options_changed.connect(self._refresh_all_quality_options)
        self.options_panel.apply_preferred_quality_requested.connect(self._apply_preferred_quality_to_all)
        self.options_panel.quality_preset_applied.connect(self._apply_quality_preset_to_all)

        # Item 43: metered-connection detection state. Initialized to
        # None here (rather than alongside _setup_metered_detection
        # later in __init__) so the Settings → Automation page built
        # by _build_ui below can query it while constructing the
        # "Pause on metered" checkbox. The checkbox is created
        # disabled; _setup_metered_detection re-enables it if the
        # platform backend turns out to support the Metered feature.
        self._qnetinfo = None
        # Phase 2: update actions must be built before _build_menu, since
        # _build_update_menu now just adds the pre-built QAction objects.
        self._build_update_actions()
        self._build_menu()
        self._build_ui()
        # Phase 7: window-level shortcuts. Installed after _build_ui
        # because some handlers reference widgets that only exist once
        # the pages are built (add_all_btn, url_text, queue_widget, etc).
        self._install_shortcuts()
        self.queue_manager.history_entry.connect(self.history_widget.add_entry)
        if hasattr(self, "torrents_page"):
            self.torrents_page.history_entry.connect(self._add_torrent_history)
            self.torrents_page.show_in_history.connect(self._show_torrent_in_history)
            self.torrents_page.media_feed_items.connect(self._queue_feed_items)
        self.queue_manager.file_relocated.connect(self.history_widget.relocate_file)
        self.queue_manager.set_post_download_rules_provider(lambda: self.settings.get("post_download_rules", []))
        self._setup_tray()
        self.options_panel.apply_settings(self.settings)
        self.queue_manager.set_retry_policy(self.options_panel.retry_policy())
        selected_profile_id = self.settings.get("download_profile_id", "")
        if selected_profile_id:
            self._apply_download_profile(selected_profile_id)
        self.media_type_combo.setCurrentIndex(self.media_type_combo.findData(self.options_panel.media_type()))
        self.queue_widget.concurrency_spin.setValue(self.settings.get("max_concurrent_downloads", 2))

        # ------------------------------------------------------------------
        # H15: restore the speed limit + per-site cap.
        # ------------------------------------------------------------------
        if hasattr(self.queue_widget, "speed_limit_combo"):
            self.queue_widget.speed_limit_combo.setCurrentText(self.settings.get("speed_limit", SPEED_LIMIT_OPTIONS[0]))
        if hasattr(self.queue_widget, "custom_speed_edit"):
            self.queue_widget.custom_speed_edit.setText(self.settings.get("custom_speed", ""))
        # Give QueueManager a live view of the speed limit so
        # _start_worker can read it at start-time rather than relying
        # on whatever value was current when the item was enqueued.
        # Bound method, not a lambda: the QueueWidget lives as long as
        # the window, and a bound-method reference is what
        # _speed_limit_provider expects.
        self.queue_manager.set_speed_limit_provider(self._current_speed_limit)
        # Several proxies in the proxy box are used in turn (core.net.proxy_pool); keep the queue's pool in step with it.
        self.options_panel.proxy_edit.textChanged.connect(self._sync_proxy_pool)
        self.options_panel.proxy_edit.textChanged.connect(self._publish_default_proxy)
        self.options_panel.proxy_policy_combo.currentIndexChanged.connect(self._sync_proxy_pool)
        self.options_panel.proxy_rules_edit.textChanged.connect(self._sync_proxy_pool)
        self._publish_default_proxy()
        self._sync_proxy_pool()
        # Phase 5 item 8: separate handler for queue-complete so it can
        # start the countdown / execute the configured action without
        # contending with notify.
        self.queue_manager.queue_complete.connect(self._on_queue_complete)
        # Phase 7 item 11: route webhook events to a background POST.
        self.queue_manager.webhook_event.connect(self._on_webhook_event)
        # Phase 5 item 8: timer for the completion-action countdown.
        # Single-shot per second, restarted on each tick while active.
        self._completion_action_timer = QTimer(self)
        self._completion_action_timer.setInterval(1000)
        self._completion_action_timer.timeout.connect(self._tick_completion_action)
        self._completion_action_remaining = 0
        self._completion_action_kind = ""
        # Item 8: give QueueManager a live view of the user's stall
        # timeout. Read on every stall-check tick, so a change takes
        # effect within 30 s without needing a restart.
        self.queue_manager.set_stall_timeout_provider(self.options_panel.stall_timeout_seconds)
        # #17: per-site request-delay provider, mirroring the
        # speed-limit provider wired a few lines above. Returns
        # (min_ms, max_ms) for the URL when a per-site override
        # exists in settings.
        self.queue_manager.set_request_delay_provider(self._current_per_site_request_delay)
        per_domain_cap = int(self.settings.get("max_concurrent_per_domain", 2) or 2)
        self.queue_widget.per_domain_spin.setValue(per_domain_cap)
        self.queue_manager.set_max_concurrent_per_domain(per_domain_cap)
        # load_scheduled_start commits the value to the manager
        # unconditionally (unlike the edit's own editingFinished, which
        # filters invalid text) so a malformed persisted value fires
        # the manager's one-time "invalid schedule" notification. The
        # restore_schedule_target call then overrides the pin with the
        # persisted one - see QueueWidget.load_scheduled_start and
        # QueueManager.restore_schedule_target for why both are needed.
        self.queue_widget.load_scheduled_start(self.settings.get("scheduled_start", ""))
        self.queue_manager.restore_schedule_target(self.settings.get("scheduled_start_at", ""))
        self.queue_manager.load_queue_settings()
        self.queue_widget.notify_on_complete_check.setChecked(self.settings.get("notify_on_complete", True))
        self.queue_widget.notify_all_done_check.setChecked(self.settings.get("notify_only_when_all_done", False))

        self.clipboard_monitor_check.setChecked(self.settings.get("clipboard_monitor", False))
        self.drop_zone_check.setChecked(bool(self.settings.get("drop_zone_visible", False)))
        self.private_mode_check.setChecked(self.settings.get("private_mode", False))
        # PART 2: keep the top-bar chip + wipe button in sync with the
        # private-mode checkbox.
        if hasattr(self, "_private_session_chip"):
            self.private_mode_check.toggled.connect(
                self._private_session_chip.setVisible,
            )
            self.private_mode_check.toggled.connect(
                self._wipe_session_btn.setVisible,
            )
            self._private_session_chip.setVisible(self.private_mode_check.isChecked())
            self._wipe_session_btn.setVisible(self.private_mode_check.isChecked())
        self.watch_folder_edit.setText(self.settings.get("watch_folder_path", ""))
        self.watch_folder_check.setChecked(self.settings.get("watch_folder_enabled", False))
        # Item 43: metered-connection detection. `_qnetinfo` was
        # initialized to None earlier in __init__ (before _build_ui,
        # which constructs the Settings → Automation checkbox).
        # _setup_metered_detection populates it (and enables the
        # checkbox) when the platform backend supports Metered, or
        # leaves both at their "unsupported" state otherwise.
        #
        # Do NOT reassign `self._qnetinfo = None` here — that would
        # clobber whatever _setup_metered_detection just detected and
        # leave the checkbox permanently disabled.
        self._setup_metered_detection()
        if hasattr(self, "pause_on_metered_check"):
            self.pause_on_metered_check.blockSignals(True)
            self.pause_on_metered_check.setChecked(self.settings.get("pause_on_metered", False))
            self.pause_on_metered_check.blockSignals(False)
        # Items 51, 52: new settings live on widgets created during
        # _build_ui, which has already run by this point.
        if hasattr(self, "categorize_enabled_check"):
            self.categorize_enabled_check.setChecked(
                self.settings.get("categorize_enabled", False),
            )
            from core.base import DEFAULT_CATEGORY_FOLDERS

            for cat_key, edit in self._category_folder_edits.items():
                edit.setText(
                    self.settings.get(
                        f"category_folder_{cat_key}",
                        DEFAULT_CATEGORY_FOLDERS.get(cat_key, cat_key.capitalize()),
                    ),
                )
        if hasattr(self, "_aux_subfolder_checks"):
            for aux_key, check in self._aux_subfolder_checks.items():
                check.setChecked(
                    self.settings.get(f"aux_subfolder_{aux_key}", False),
                )

        self.follow_system_check.setChecked(self.theme_mode == "system")
        self._apply_theme(self.dark_mode)
        if self.theme_mode == "system":
            self._sync_theme_with_system()

        self._auto_update_check_enabled = self.settings.get("auto_check_ytdlp_updates", True)

        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self._auto_save)
        self._autosave_timer.start(30000)

        self._restore_window_state()
        QTimer.singleShot(150, self._startup_dependency_check)
        QTimer.singleShot(4000, self._auto_clean_stale_partials)
        # Optional "once a day while the app is open" repeat; the sweep itself checks the settings each time.
        self._stale_clean_timer = QTimer(self)
        self._stale_clean_timer.timeout.connect(self._auto_clean_stale_daily)
        self._stale_clean_timer.start(24 * 3600 * 1000)
        QTimer.singleShot(300, self._check_saved_queue_state)
        QTimer.singleShot(2000, self._maybe_auto_check_ytdlp_update)
        QTimer.singleShot(2500, self._maybe_auto_check_app_update)
        # PART 2: crash recovery report. Runs last so the queue-restore
        # prompt (fired by _check_saved_queue_state at 300ms) has already
        # had a chance to show. Deferred to allow any dialog above to
        # stack properly.
        if self._previous_crash_timestamp is not None:
            QTimer.singleShot(400, self._show_crash_recovery_report)

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasText():
            event.acceptProposedAction()
            self.statusBar().showMessage(tr("Drop to add links", "MainWindow"))
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasText():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:
        self.statusBar().clearMessage()
        super().dragLeaveEvent(event)

    @property
    def _shell(self):
        ctrl = self.__dict__.get("__shell_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__shell_ctrl"] = ShellController(self)
        return ctrl

    def _install_shortcuts(self):
        return self._shell._install_shortcuts()

    def _shortcut_handlers(self):
        return self._shell._shortcut_handlers()

    def _bind_shortcuts(self):
        return self._shell._bind_shortcuts()

    def _edit_shortcuts(self):
        return self._shell._edit_shortcuts()

    def _focus_url_box(self):
        return self._shell._focus_url_box()

    def _focus_download_button(self):
        return self._shell._focus_download_button()

    def _focus_page_filter(self):
        return self._shell._focus_page_filter()

    def _escape_current_page(self):
        return self._shell._escape_current_page()

    def _current_page_name(self):
        return self._shell._current_page_name()

    def _restore_window_state(self):
        return self._shell._restore_window_state()

    def dropEvent(self, event):
        return self._shell.dropEvent(event)

    def _initial_window_size(self):
        return self._shell._initial_window_size()

    def _publish_default_proxy(self, *_args):
        return self._shell._publish_default_proxy(*_args)

    def _sync_proxy_pool(self, *_args):
        return self._shell._sync_proxy_pool(*_args)
