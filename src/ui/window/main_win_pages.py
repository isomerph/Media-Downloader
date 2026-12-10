"""PagesMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QIcon,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    APP_NAME,
    QUALITY_PRESETS,
    tr,
)
from core.processing import media as raw_options
from ui.dialogs.dialogs import (
    show_about_dialog,
)
from ui.pages.panels import SimpleFormatPicker, make_level_switch
from ui.queue_view.lists import HistoryWidget, QueueWidget
from ui.toolkit import kit as icons
from ui.toolkit import kit as ui_kit
from ui.toolkit.kit import FadeStack, FlowLayout, NavRailDelegate, NavRailList, UrlDropTextEdit
from ui.window.main_parts import _NAV_ITEMS
from ui.window.main_support import _muted


class _NavAutoCollapse(QObject):
    """Watches the main window's size so the navigation rail can collapse itself in a narrow window."""

    def __init__(self, window) -> None:
        super().__init__(window)
        self._window = window

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Resize and obj is self._window:
            self._window._auto_collapse_nav(event.size().width())
        return False


class PagesMixin:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    # ------------------------------------------------------------------
    # Menu bar
    # ------------------------------------------------------------------

    def _build_menu(self) -> None:
        """Phase 2: trimmed from 5 menus / ~25 items to 2 menus / 6 items."""
        menubar = self.menuBar()

        file_menu = menubar.addMenu(tr("&File", "MenuBar"))
        file_menu.addAction(
            QAction(
                tr("Import URLs...", "MenuBar"),
                self,
                shortcut="Ctrl+O",
                triggered=self._import_urls,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Export URLs...", "MenuBar"),
                self,
                shortcut="Ctrl+S",
                triggered=self._export_urls,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Make this my default download manager...", "MenuBar"),
                self,
                triggered=self._open_default_setup,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Send from phone...", "MenuBar"),
                self,
                triggered=self._open_pairing,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Hotkey to add the copied link...", "MenuBar"),
                self,
                triggered=self._configure_hotkey,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Privacy and statistics...", "MenuBar"),
                self,
                triggered=self._open_privacy,
            )
        )
        file_menu.addSeparator()
        # Item 48: job-file export/import. Distinct from "Export URLs"
        # because it carries the full options snapshot for
        # reproducibility, and from "Export Settings" (in Settings) -
        # a job file is the *inputs* to a batch, not the app config.
        file_menu.addAction(
            QAction(
                tr("Export job file...", "MenuBar"),
                self,
                triggered=self._export_job_file,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Import job file...", "MenuBar"),
                self,
                triggered=self._import_job_file,
            )
        )
        file_menu.addSeparator()
        file_menu.addAction(
            QAction(
                tr("Site profiles...", "MenuBar"),
                self,
                triggered=self._open_site_profiles_dialog,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Site rules...", "MenuBar"),
                self,
                triggered=self._open_site_rules_dialog,
            )
        )
        file_menu.addSeparator()
        # Phase 7 item 13: comprehensive export/import. Distinct from
        # "Export URLs" (URLs only) and "Export job file" (URLs +
        # per-download options) - this is the full user state, including
        # profiles, rules, and site defaults, with secrets stripped.
        file_menu.addAction(
            QAction(
                tr("Export everything...", "MenuBar"),
                self,
                triggered=self._export_everything,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Import everything...", "MenuBar"),
                self,
                triggered=self._import_everything,
            )
        )
        file_menu.addSeparator()
        file_menu.addAction(
            QAction(
                tr("Clean Up Partial Files...", "MenuBar"),
                self,
                triggered=self._cleanup_orphaned_partials,
            )
        )
        # PART 2: redacted diagnostic bundle for bug reports.
        file_menu.addAction(
            QAction(
                tr("Export diagnostic bundle...", "MenuBar"),
                self,
                triggered=self._export_diagnostic_bundle,
            )
        )

        file_menu.addAction(
            QAction(
                tr("Audio Processing...", "MenuBar"),
                self,
                triggered=self._open_audio_processing,
            )
        )

        file_menu.addAction(
            QAction(
                tr("Video Processing...", "MenuBar"),
                self,
                triggered=self._open_video_processing,
            )
        )

        file_menu.addSeparator()
        file_menu.addAction(
            QAction(
                tr("Exit", "MenuBar"),
                self,
                shortcut="Ctrl+Q",
                triggered=self._exit_application,
            )
        )

        help_menu = menubar.addMenu(tr("&Help", "MenuBar"))
        help_menu.addAction(
            QAction(
                tr("Keyboard Shortcuts", "MenuBar"),
                self,
                triggered=self._edit_shortcuts,
            )
        )
        help_menu.addAction(
            QAction(
                tr("User guide", "MenuBar"),
                self,
                triggered=self._open_user_guide,
            )
        )
        help_menu.addAction(
            QAction(
                tr("Replay the first-run tour", "MenuBar"),
                self,
                triggered=self._replay_first_run_tour,
            )
        )
        help_menu.addSeparator()
        help_menu.addAction(
            QAction(
                tr("About", "MenuBar"),
                self,
                triggered=lambda: show_about_dialog(self),
            )
        )
        self._build_update_menu(help_menu)

    def _open_user_guide(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from core.help_topics import guide_url

        QDesktopServices.openUrl(QUrl(guide_url()))

    def _replay_first_run_tour(self) -> None:
        """Show the first-run wizard again. It is for looking: whatever it returns is not applied."""
        from ui.dialogs.dialogs import run_first_run_wizard

        run_first_run_wizard(self)
        self._toasts.show(tr("The tour is only a preview; no settings were changed.", "MainWindow"), "info")

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        content_column = QWidget()
        content_layout = QVBoxLayout(content_column)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._build_top_bar())

        self.pages = FadeStack()
        content_layout.addWidget(self.pages, 1)
        root.addWidget(content_column, 1)

        page_builders = {
            "download": self._build_download_page,
            "queue": self._build_queue_page,
            "torrents": self._build_torrents_page,
            "history": self._build_history_page,
            "tools": self._build_tools_page,
            "settings": self._build_settings_page,
        }
        for name, _icon_name, _label in _NAV_ITEMS:
            self.pages.addWidget(page_builders[name]())

        self.nav_list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self._show_page("download")

        self._build_status_bar()

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        self._sidebar = sidebar
        v = QVBoxLayout(sidebar)
        v.setContentsMargins(10, 16, 10, 12)
        v.setSpacing(4)

        # The collapse button sits above the brand name; collapsed, the rail shows only icons.
        self.nav_toggle_btn = QToolButton()
        self.nav_toggle_btn.setObjectName("navToggle")
        self.nav_toggle_btn.setAutoRaise(True)
        self.nav_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.nav_toggle_btn.setIconSize(QSize(18, 18))
        self.nav_toggle_btn.setFixedSize(36, 36)
        self.nav_toggle_btn.setStyleSheet(
            "QToolButton#navToggle { border: none; background: transparent; border-radius: 18px; padding: 0; min-width: 0; min-height: 0; }"
            "QToolButton#navToggle:hover { background: rgba(127, 127, 127, 40); }"
        )
        self.nav_toggle_btn.clicked.connect(lambda: self._set_nav_collapsed(not self._nav_collapsed, remember=True))
        v.addWidget(self.nav_toggle_btn, 0, Qt.AlignLeft)

        self._nav_brand = QLabel(APP_NAME)
        self._nav_brand.setProperty("role", "title")
        self._nav_brand.setWordWrap(True)
        v.addWidget(self._nav_brand)
        v.addSpacing(10)

        self.nav_list = NavRailList()
        self.nav_list.setObjectName("navList")
        self.nav_list.setFrameShape(QListWidget.NoFrame)
        self.nav_list.setIconSize(QSize(18, 18))
        self.nav_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self._nav_delegate = NavRailDelegate(self.nav_list)
        self.nav_list.setItemDelegate(self._nav_delegate)

        self._nav_rows = {}
        for row, (name, icon_name, label) in enumerate(_NAV_ITEMS):
            item = QListWidgetItem(tr(label, "MainWindow"))
            item.setToolTip(tr(label, "MainWindow"))  # the only label left when the rail is collapsed
            item.setData(Qt.UserRole, name)
            item.setData(Qt.UserRole + 1, icon_name)
            self.nav_list.addItem(item)
            self._nav_rows[name] = row

        v.addWidget(self.nav_list, 1)

        self._nav_collapsed = False
        self._nav_user_choice = self.settings.get("nav_collapsed")  # True / False once the user picked, else automatic
        self.installEventFilter(_NavAutoCollapse(self))
        self._set_nav_collapsed(bool(self._nav_user_choice), remember=False)

        self._refresh_nav_icons()
        ui_kit.theme_changed().connect(self._refresh_nav_icons)
        ui_kit.theme_changed().connect(self._refresh_tool_card_icons)
        return sidebar

    NAV_WIDE, NAV_NARROW, NAV_AUTO_COLLAPSE_BELOW = 200, 68, 900

    def _set_nav_collapsed(self, collapsed: bool, remember: bool = False) -> None:
        """Show the navigation rail as icons only (or with names). ``remember`` keeps the user's own choice."""
        self._nav_collapsed = bool(collapsed)
        if remember:
            self._nav_user_choice = self._nav_collapsed
            self.settings["nav_collapsed"] = self._nav_collapsed
        self._sidebar.setFixedWidth(self.NAV_NARROW if collapsed else self.NAV_WIDE)
        self._nav_brand.setVisible(not collapsed)
        self.nav_list.setProperty("collapsed", self._nav_collapsed)
        self.nav_list.viewport().update()
        tip = (
            tr("Show the navigation names", "MainWindow")
            if collapsed
            else tr("Collapse the navigation to icons", "MainWindow")
        )
        self.nav_toggle_btn.setToolTip(tip)
        self.nav_toggle_btn.setAccessibleName(tip)
        self._refresh_nav_toggle_icon()

    def _refresh_nav_toggle_icon(self) -> None:
        pixmap = icons.pixmap("chevron-right", ui_kit.palette()["muted"], 18, 2)
        if not self._nav_collapsed:
            pixmap = pixmap.transformed(QTransform().scale(-1, 1))  # points left: collapse
        self.nav_toggle_btn.setIcon(QIcon(pixmap))

    def _auto_collapse_nav(self, width: int) -> None:
        """Follow the window width until the user has chosen: a narrow window gets the icon-only rail."""
        if self._nav_user_choice is None:
            narrow = width < self.NAV_AUTO_COLLAPSE_BELOW
            if narrow != self._nav_collapsed:
                self._set_nav_collapsed(narrow, remember=False)

    def _add_torrent_history(self, entry: dict) -> None:
        """A finished torrent goes to History once (same name and folder is not added twice)."""
        for old in self.history_widget.history:
            if (
                old.get("format") == "Torrent"
                and old.get("title") == entry.get("title")
                and old.get("folder") == entry.get("folder")
            ):
                return
        self.history_widget.add_entry(entry)

    def _show_torrent_in_history(self, name: str) -> None:
        self._show_page("history")
        self.history_widget.search_edit.setText(name)

    def _show_page(self, name: str) -> None:
        row = self._nav_rows.get(name)
        if row is not None:
            self.nav_list.setCurrentRow(row)
        if name == "settings" and hasattr(self, "settings_tabs"):
            self._refresh_settings_marks()  # the dots reflect what was changed since the last visit

    def _refresh_nav_icons(self, *_args) -> None:
        palette = ui_kit.palette()
        for row in range(self.nav_list.count()):
            item = self.nav_list.item(row)
            icon_name = item.data(Qt.UserRole + 1)
            icon = QIcon()
            icon.addPixmap(
                icons.pixmap(icon_name, palette["muted"], 18, 2),
                QIcon.Normal,
                QIcon.Off,
            )
            icon.addPixmap(
                icons.pixmap(icon_name, palette["on_container"], 18, 2, filled=True),
                QIcon.Selected,
                QIcon.Off,
            )
            item.setIcon(icon)
        self._nav_delegate.set_colors(palette["accent"], palette["accent_fg"])
        if hasattr(self, "nav_toggle_btn"):
            self._refresh_nav_toggle_icon()
        self.nav_list.viewport().update()

    def _refresh_tool_card_icons(self, *_args) -> None:
        """Re-tint the Tools page card-header icons for the current theme."""
        if not self._tool_card_icons:
            return
        palette = ui_kit.palette()
        for label, icon_name in self._tool_card_icons:
            label.setPixmap(icons.pixmap(icon_name, palette["accent"], 22, 2))

    def _refresh_nav_badge(self) -> None:
        counts = self.queue_manager.summary_counts()
        badge = counts["active"] + counts["queued"]
        self._nav_delegate.set_badge(self._nav_rows["queue"], badge)
        torrents = self._torrent_activity()
        self._nav_delegate.set_badge(self._nav_rows["torrents"], torrents["active"] + torrents["queued"])
        self.nav_list.viewport().update()

    def _build_top_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("topBar")
        bar.setFixedHeight(max(48, self.fontMetrics().height() + 22))

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 6, 16, 6)
        layout.setSpacing(8)

        self.topbar_context_label = QLabel("")
        self.topbar_context_label.setProperty("role", "subtitle")
        layout.addWidget(self.topbar_context_label)

        # PART 2: private-session indicator. Visible only when the
        # download page's "Private download" checkbox is on. Provides
        # a one-click "wipe this session" action that clears the
        # developer log box and empties the URL box — the two
        # session-scoped stores that can carry private titles/paths.
        self._private_session_chip = QLabel(
            tr("\U0001f512 Private session", "MainWindow"),
        )
        self._private_session_chip.setProperty("role", "chip")
        self._private_session_chip.setToolTip(
            tr(
                "New downloads will save to a hidden folder and skip history / stats.",
                "MainWindow",
            )
        )
        self._private_session_chip.setVisible(False)
        layout.addWidget(self._private_session_chip)

        self._wipe_session_btn = QPushButton(
            tr("Wipe this session", "MainWindow"),
        )
        self._wipe_session_btn.setProperty("variant", "text")
        self._wipe_session_btn.setToolTip(
            tr(
                "Clear the URL box and the developer log for this session. History and settings are not touched.",
                "MainWindow",
            )
        )
        self._wipe_session_btn.clicked.connect(self._wipe_private_session)
        self._wipe_session_btn.setVisible(False)
        layout.addWidget(self._wipe_session_btn)

        layout.addStretch(1)

        self.paste_link_btn = ui_kit.IconPushButton(
            tr("Paste link", "MainWindow"),
            "clipboard-paste",
            "tonal",
        )
        self.paste_link_btn.setToolTip(
            tr("Paste the first link from your clipboard", "MainWindow"),
        )
        # Item 6: an icon+label button whose meaning depends on
        # "clipboard" context. The visible label is "Paste link",
        # which a screen reader would read literally; the accessible
        # name spells out that it reads from the system clipboard so
        # a blind user knows where the data comes from.
        self.paste_link_btn.setAccessibleName(
            tr("Paste link from clipboard", "MainWindow"),
        )
        self.paste_link_btn.clicked.connect(self._paste_link_from_clipboard)
        layout.addWidget(self.paste_link_btn)

        return bar

    def _paste_link_from_clipboard(self) -> None:
        try:
            text = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            text = ""
        if not text.strip():
            self._toast(tr("Clipboard is empty.", "MainWindow"), "info")
            return
        candidates = self._extract_url_candidates(text)
        accepted = [url for url in candidates if self._url_allowed(url)]
        if not accepted:
            self._toast(tr("No links found in the clipboard.", "MainWindow"), "info")
            return
        for url in accepted:
            self._insert_url_line(url)
        self._show_page("download")
        self.url_text.setFocus()
        self._toast(
            tr("Pasted {count} link(s) from the clipboard.", "MainWindow").format(count=len(accepted)),
            "success",
        )

    def _page_header(self, text: str) -> QLabel:
        header = QLabel(text)
        header.setProperty("role", "header")
        return header

    # ------------------------------------------------------------------
    # Download page (Phase 3)
    # ------------------------------------------------------------------

    def _build_download_page(self) -> QWidget:
        """Download page: scroll area with the flow content, plus a
        sticky bar pinned to the bottom holding the primary action so
        it never scrolls off screen."""
        page = QWidget()
        page.setObjectName("pageRoot")
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        inner = QWidget()
        inner.setObjectName("pageRoot")
        scroll.setWidget(inner)

        layout = QVBoxLayout(inner)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        layout.addWidget(self._page_header(tr("Download", "MainWindow")))

        # Phase 6: dynamic banner host. Missing-tool, network-failure,
        # and folder problems appear here, above the URL box, where the
        # user sees them without a modal stealing focus. Widget is kept
        # empty until a banner is added, so it takes no vertical space
        # in the common case.
        self._banner_host_widget = QWidget()
        self._banner_host = QVBoxLayout(self._banner_host_widget)
        self._banner_host.setContentsMargins(0, 0, 0, 0)
        self._banner_host.setSpacing(6)
        layout.addWidget(self._banner_host_widget)

        layout.addWidget(self._build_url_box())

        choice_row = FlowLayout(h_spacing=8, v_spacing=6)  # wraps instead of forcing a horizontal scrollbar
        self._download_as_label = QLabel(tr("Download as", "MainWindow"))
        choice_row.addWidget(self._download_as_label)
        self.media_type_combo = QComboBox()
        self.media_type_combo.addItem(tr("Video", "MainWindow"), "video")
        self.media_type_combo.addItem(tr("Audio only", "MainWindow"), "audio")
        self.media_type_combo.currentIndexChanged.connect(self._on_media_type_choice_changed)
        self.media_type_combo.setAccessibleName(
            tr("Download as", "MainWindow"),
        )
        choice_row.addWidget(self.media_type_combo)

        self._profile_label = QLabel(tr("Profile", "MainWindow"))
        choice_row.addWidget(self._profile_label)
        self.download_preset_combo = QComboBox()
        self.download_preset_combo.addItem(tr("Recommended", "MainWindow"), "")
        for preset in QUALITY_PRESETS:
            self.download_preset_combo.addItem(preset, preset)
        self._refresh_download_profile_combo()
        self.download_preset_combo.currentIndexChanged.connect(self._on_download_preset_changed)
        self.download_preset_combo.setAccessibleName(
            tr("Download profile", "MainWindow"),
        )
        self.download_preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.download_preset_combo.setMinimumContentsLength(18)
        choice_row.addWidget(self.download_preset_combo)
        save_profile_btn = QPushButton(tr("Save profile...", "MainWindow"))
        save_profile_btn.setProperty("variant", "text")
        save_profile_btn.clicked.connect(self._save_download_profile)
        choice_row.addWidget(save_profile_btn)
        manage_profiles_btn = QPushButton(tr("Manage", "MainWindow"))
        manage_profiles_btn.setProperty("variant", "text")
        manage_profiles_btn.clicked.connect(self._manage_download_profiles)
        choice_row.addWidget(manage_profiles_btn)
        # Item 50: set the currently-selected profile as the default for
        # the selected link's host. Visible only when one card is
        # selected (see _on_selection_changed) so it's not a dead
        # control in the empty state.
        self.set_site_default_btn = QPushButton(tr("Default for site", "MainWindow"))
        self.set_site_default_btn.setProperty("variant", "text")
        self.set_site_default_btn.setToolTip(
            tr(
                "Save the current profile as the default for this link's host. "
                "It's applied automatically when queuing other links from that site.",
                "MainWindow",
            )
        )
        self.set_site_default_btn.clicked.connect(self._set_site_default_for_selected)
        self.set_site_default_btn.setVisible(False)
        choice_row.addWidget(self.set_site_default_btn)
        self.level_switch = make_level_switch(self.settings.get("ui_level"))
        self.level_switch.valueChanged.connect(self._on_ui_level_changed)
        choice_row.addWidget(self.level_switch)
        layout.addLayout(choice_row)

        # ---- Phase 3: link cards -----------------------------------
        self._link_cards_frame = QFrame()
        self._link_cards_frame.setObjectName("linkCardsFrame")
        self._link_cards_frame.setFrameShape(QFrame.NoFrame)
        self._link_cards_frame.setVisible(False)
        self._link_cards_layout = QVBoxLayout(self._link_cards_frame)
        self._link_cards_layout.setContentsMargins(0, 0, 0, 0)
        self._link_cards_layout.setSpacing(8)
        layout.addWidget(self._link_cards_frame)

        # ---- Phase 3: shared format controls -----------------------
        format_row = FlowLayout(h_spacing=8, v_spacing=6)
        self._format_summary_label = _muted(tr("Add a link to choose its format", "MainWindow"))
        format_row.addWidget(self._format_summary_label)
        self.apply_to_all_btn = QPushButton(tr("Apply to all", "MainWindow"))
        self.apply_to_all_btn.setProperty("variant", "text")
        self.apply_to_all_btn.setVisible(False)
        self.apply_to_all_btn.clicked.connect(self._apply_selected_format_to_all)
        format_row.addWidget(self.apply_to_all_btn)
        advanced_options_btn = QPushButton(tr("Advanced options...", "MainWindow"))
        advanced_options_btn.setProperty("variant", "text")
        advanced_options_btn.clicked.connect(self._open_advanced_options)
        format_row.addWidget(advanced_options_btn)
        self.simple_picker = SimpleFormatPicker()
        self.simple_picker.qualityChanged.connect(self._on_simple_quality)
        self.simple_picker.containerChanged.connect(self._on_simple_container)
        layout.addWidget(self.simple_picker)
        layout.addLayout(format_row)
        self._advanced_only_widgets = [
            self._profile_label,
            self.download_preset_combo,
            save_profile_btn,
            manage_profiles_btn,
            advanced_options_btn,
            self._format_summary_label,
        ]
        self._simple_syncing = False
        self._file_mode = False
        # Everything that only makes sense for video and audio; hidden while every link is a plain file.
        self._media_only_widgets = [
            self._download_as_label,
            self.media_type_combo,
            self._profile_label,
            self.download_preset_combo,
            save_profile_btn,
            manage_profiles_btn,
            self.set_site_default_btn,
            self.simple_picker,
            self.apply_to_all_btn,
            advanced_options_btn,
        ]
        self._apply_ui_level(self.settings.get("ui_level"))
        self._recent_commands = []
        raw_options.set_active(self.settings.get("raw_ydl_options", ""))
        layout.addWidget(self._build_folder_box())
        layout.addStretch(1)

        page_layout.addWidget(scroll, 1)

        # ---- Phase 3: sticky download bar ---------------------------
        sticky = QFrame()
        sticky.setObjectName("downloadStickyBar")
        sticky_layout = QHBoxLayout(sticky)
        sticky_layout.setContentsMargins(18, 10, 18, 10)
        sticky_layout.setSpacing(10)

        self.private_mode_check = QCheckBox(tr("Private download", "MainWindow"))
        self.private_mode_check.setToolTip(
            tr(
                "Saves to a hidden folder and excludes this download from history and statistics.",
                "MainWindow",
            )
        )
        sticky_layout.addWidget(self.private_mode_check)

        self._sticky_summary = QLabel("")
        self._sticky_summary.setProperty("role", "muted")
        sticky_layout.addWidget(self._sticky_summary)

        self.package_edit = QLineEdit()
        self.package_edit.setPlaceholderText(tr("Package name (optional)", "MainWindow"))
        self.package_edit.setToolTip(
            tr(
                "Name this batch to save it in its own folder and group it in the queue. Leave empty for the usual "
                "behaviour.",
                "MainWindow",
            )
        )
        self.package_edit.setMaxLength(80)
        self.package_edit.setClearButtonEnabled(True)
        self.package_edit.setMaximumWidth(220)
        self.package_edit.setVisible(self.settings.get("ui_level") != "simple")  # appears with 2+ links in Simple mode
        sticky_layout.addWidget(self.package_edit)

        sticky_layout.addStretch(1)

        self.add_all_btn = ui_kit.IconPushButton(
            tr("Download", "MainWindow"),
            "download",
            "accent",
        )
        self.add_all_btn.setEnabled(False)
        self.add_all_btn.clicked.connect(self._add_all_to_queue)
        sticky_layout.addWidget(self.add_all_btn)

        page_layout.addWidget(sticky)

        return page

    def _card_title(self, text: str) -> QLabel:
        """Same card heading as the Tools and History pages."""
        label = QLabel(text)
        label.setProperty("role", "title")
        return label

    def _build_url_box(self) -> QGroupBox:
        box = QGroupBox()
        box.setObjectName("addBox")
        v = QVBoxLayout(box)
        v.addWidget(self._card_title(tr("Add links", "MainWindow")))

        self.url_text = UrlDropTextEdit()
        self.url_text.setFixedHeight(90)
        self.url_text.setPlaceholderText(
            tr(
                "Paste one or more links, one per line, or drop them here. For a file link you can add its SHA-256 after it to verify the download.",
                "MainWindow",
            )
        )
        self.url_text.textChanged.connect(self._schedule_scan)
        self.url_text.setContextMenuPolicy(Qt.CustomContextMenu)
        self.url_text.customContextMenuRequested.connect(self._show_url_context_menu)
        v.addWidget(self.url_text)

        # Phase 3: the three competing buttons (Clean / Preview / Rules)
        # collapse into one labelled overflow menu.
        tools_row = QHBoxLayout()
        self._url_tools_btn = QToolButton()
        self._url_tools_btn.setText(tr("URL tools", "MainWindow"))
        self._url_tools_btn.setPopupMode(QToolButton.InstantPopup)
        tools_menu = QMenu(self._url_tools_btn)
        tools_menu.addAction(tr("Clean URL List", "MainWindow"), self._clean_url_list)
        tools_menu.addAction(tr("Preview / Normalize...", "MainWindow"), self._preview_urls)
        tools_menu.addAction(tr("URL Allow/Block Rules...", "MainWindow"), self._manage_url_rules)
        tools_menu.addSeparator()
        # Phase 5 item 11: build a yt-dlp search expression. The result
        # is a ytsearchN: pseudo-URL that goes into the box like any
        # other link; yt-dlp expands it to a playlist of results.
        tools_menu.addAction(
            tr("Search sites...", "MainWindow"),
            self._open_search_sites_dialog,
        )
        tools_menu.addAction(
            tr("Grab links from a page...", "MainWindow"),
            self._open_site_grabber,
        )
        tools_menu.addSeparator()
        tools_menu.addAction(tr("Clear all links", "MainWindow"), self._clear_urls)
        self._url_tools_btn.setMenu(tools_menu)
        tools_row.addWidget(self._url_tools_btn)
        tools_row.addStretch(1)
        v.addLayout(tools_row)

        self._url_status_label = _muted("")
        v.addWidget(self._url_status_label)
        self._torrent_links_btn = QPushButton("")
        self._torrent_links_btn.setAccessibleName(tr("Send torrent links to the Torrents page", "MainWindow"))
        self._torrent_links_btn.setVisible(False)
        self._torrent_links_btn.clicked.connect(self._send_torrent_links)
        v.addWidget(self._torrent_links_btn, 0, Qt.AlignLeft)

        return box

    def _build_folder_box(self) -> QGroupBox:
        box = QGroupBox()
        outer = QVBoxLayout(box)
        outer.addWidget(self._card_title(tr("Save location", "MainWindow")))
        row = QHBoxLayout()
        outer.addLayout(row)

        self.folder_edit = QLineEdit(self.settings.get("folder", str(Path.home() / "Downloads")))
        self.folder_edit.setAccessibleName(tr("Save location", "MainWindow"))
        row.addWidget(self.folder_edit, 1)

        browse_btn = ui_kit.IconPushButton(
            tr("Browse...", "MainWindow"),
            "folder-open",
            None,
        )
        browse_btn.setAccessibleName(tr("Browse for the save location", "MainWindow"))
        browse_btn.clicked.connect(self._browse_folder)
        row.addWidget(browse_btn)

        return box

    def _build_queue_page(self) -> QWidget:
        self.queue_widget = QueueWidget(self.queue_manager, lambda: self.dark_mode)
        self.queue_widget.open_folder_requested.connect(self._open_save_folder)
        self.queue_widget.fix_action_requested.connect(self._on_fix_action)
        # Item 47: report export from the Queue page's More menu.
        self.queue_widget.report_export_requested.connect(
            self._export_queue_report,
        )
        # Phase 4: let queue cards reuse the same thumbnail cache the
        # Download page populates - a video whose card has a thumbnail on
        # the Download page gets the same image in the queue.
        self.queue_widget.thumbnail_provider = self._thumbnail_for_url
        return self.queue_widget

    def _thumbnail_for_url(self, url: str):
        """Thumbnail lookup for QueueWidget. Returns a QPixmap or None;
        None just means the queue card keeps its placeholder."""
        return self._thumbnail_cache.get(url)

    def _build_torrents_page(self) -> QWidget:
        from core.downloads import torrent as torrent_core
        from ui.pages.torrents import TorrentsPage

        self.torrents_page = TorrentsPage(torrent_core.hub(), lambda: self.folder_edit.text().strip())
        self.torrents_page.message.connect(lambda text: self.statusBar().showMessage(text, 5000))
        self.torrents_page.torrent_finished.connect(
            lambda name: self._toast(tr("Torrent finished: {name}", "MainWindow").format(name=name), "success")
        )
        if torrent_core.available() and torrent_core.has_saved_torrents():
            QTimer.singleShot(0, self.torrents_page.engine)  # carry on with last session's torrents
        return self.torrents_page

    def _build_history_page(self) -> QWidget:
        self.history_widget = HistoryWidget()
        self.history_widget.redownload_requested.connect(self._redownload_from_history)
        self.history_widget.history_action_requested.connect(self._handle_history_action)
        self.history_widget.history_cleared.connect(self._offer_history_undo)
        return self.history_widget
