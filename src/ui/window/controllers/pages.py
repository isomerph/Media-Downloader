"""PagesMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QIcon,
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
from core.history.history_entry import HistoryEntry
from core.processing import media as raw_options
from core.system import suppressed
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


class PagesController:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def __init__(self, window):
        self._w = window

    def _build_menu(self) -> None:
        """Phase 2: trimmed from 5 menus / ~25 items to 2 menus / 6 items."""
        menubar = self._w.menuBar()

        file_menu = menubar.addMenu(tr("&File", "MenuBar"))
        file_menu.addAction(
            QAction(
                tr("Import URLs...", "MenuBar"),
                self._w,
                shortcut="Ctrl+O",
                triggered=self._w._import_urls,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Export URLs...", "MenuBar"),
                self._w,
                shortcut="Ctrl+S",
                triggered=self._w._export_urls,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Make this my default download manager...", "MenuBar"),
                self._w,
                triggered=self._w._open_default_setup,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Send from phone...", "MenuBar"),
                self._w,
                triggered=self._w._open_pairing,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Hotkey to add the copied link...", "MenuBar"),
                self._w,
                triggered=self._w._configure_hotkey,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Privacy and statistics...", "MenuBar"),
                self._w,
                triggered=self._w._open_privacy,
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
                self._w,
                triggered=self._w._export_job_file,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Import job file...", "MenuBar"),
                self._w,
                triggered=self._w._import_job_file,
            )
        )
        file_menu.addSeparator()
        file_menu.addAction(
            QAction(
                tr("Site profiles...", "MenuBar"),
                self._w,
                triggered=self._w._open_site_profiles_dialog,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Site rules...", "MenuBar"),
                self._w,
                triggered=self._w._open_site_rules_dialog,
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
                self._w,
                triggered=self._w._export_everything,
            )
        )
        file_menu.addAction(
            QAction(
                tr("Import everything...", "MenuBar"),
                self._w,
                triggered=self._w._import_everything,
            )
        )
        file_menu.addSeparator()
        file_menu.addAction(
            QAction(
                tr("Clean Up Partial Files...", "MenuBar"),
                self._w,
                triggered=self._w._cleanup_orphaned_partials,
            )
        )
        # PART 2: redacted diagnostic bundle for bug reports.
        file_menu.addAction(
            QAction(
                tr("Export diagnostic bundle...", "MenuBar"),
                self._w,
                triggered=self._w._export_diagnostic_bundle,
            )
        )

        file_menu.addAction(
            QAction(
                tr("Audio Processing...", "MenuBar"),
                self._w,
                triggered=self._w._open_audio_processing,
            )
        )

        file_menu.addAction(
            QAction(
                tr("Video Processing...", "MenuBar"),
                self._w,
                triggered=self._w._open_video_processing,
            )
        )

        file_menu.addSeparator()
        file_menu.addAction(
            QAction(
                tr("Exit", "MenuBar"),
                self._w,
                shortcut="Ctrl+Q",
                triggered=self._w._exit_application,
            )
        )

        help_menu = menubar.addMenu(tr("&Help", "MenuBar"))
        help_menu.addAction(
            QAction(
                tr("Keyboard Shortcuts", "MenuBar"),
                self._w,
                triggered=self._w._edit_shortcuts,
            )
        )
        help_menu.addAction(
            QAction(
                tr("User guide", "MenuBar"),
                self._w,
                triggered=self._w._open_user_guide,
            )
        )
        help_menu.addAction(
            QAction(
                tr("Replay the first-run tour", "MenuBar"),
                self._w,
                triggered=self._w._replay_first_run_tour,
            )
        )
        help_menu.addAction(
            QAction(
                tr("Set up helper tools...", "MenuBar"),
                self._w,
                triggered=self._w._open_dependency_wizard,
            )
        )
        help_menu.addSeparator()
        help_menu.addAction(
            QAction(
                tr("About", "MenuBar"),
                self._w,
                triggered=lambda: show_about_dialog(self._w),
            )
        )
        self._w._build_update_menu(help_menu)

    def _open_user_guide(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from core.help_topics import guide_url

        QDesktopServices.openUrl(QUrl(guide_url()))

    def _replay_first_run_tour(self) -> None:
        """Show the first-run wizard again. It is for looking: whatever it returns is not applied."""
        from ui.dialogs.dialogs import run_first_run_wizard

        run_first_run_wizard(self._w)
        self._w._toasts.show(tr("The tour is only a preview; no settings were changed.", "MainWindow"), "info")

    def _build_ui(self) -> None:
        central = QWidget()
        self._w.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._w._build_sidebar())

        content_column = QWidget()
        content_layout = QVBoxLayout(content_column)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._w._build_top_bar())

        self._w.pages = FadeStack()
        content_layout.addWidget(self._w.pages, 1)
        root.addWidget(content_column, 1)

        page_builders = {
            "download": self._w._build_download_page,
            "queue": self._w._build_queue_page,
            "torrents": self._w._build_torrents_page,
            "feeds": self._w._build_feeds_page,
            "history": self._w._build_history_page,
            "tools": self._w._build_tools_page,
            "settings": self._w._build_settings_page,
        }
        for name, _icon_name, _label in _NAV_ITEMS:
            self._w.pages.addWidget(page_builders[name]())

        self._w.nav_list.currentRowChanged.connect(self._w.pages.setCurrentIndex)
        self._w.nav_list.currentRowChanged.connect(self._update_page_title)
        self._w._show_page("download")
        self._update_page_title(self._w.nav_list.currentRow())

        self._w._build_status_bar()

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        self._w._sidebar = sidebar
        v = QVBoxLayout(sidebar)
        v.setContentsMargins(10, 16, 10, 12)
        v.setSpacing(4)

        # The collapse button sits above the brand name; collapsed, the rail shows only icons.
        self._w.nav_toggle_btn = QToolButton()
        self._w.nav_toggle_btn.setObjectName("navToggle")
        self._w.nav_toggle_btn.setAutoRaise(True)
        self._w.nav_toggle_btn.setCursor(Qt.PointingHandCursor)
        self._w.nav_toggle_btn.setIconSize(QSize(20, 20))
        self._w.nav_toggle_btn.setFixedSize(36, 36)
        self._w.nav_toggle_btn.clicked.connect(
            lambda: self._w._set_nav_collapsed(not self._w._nav_collapsed, remember=True)
        )
        # In its own row so it lines up with the icons below it: centred over the rail when collapsed, over the
        # icon column when the names are shown.
        self._w._nav_toggle_row = QHBoxLayout()
        self._w._nav_toggle_row.setContentsMargins(0, 0, 0, 0)
        self._w._nav_toggle_row.addWidget(self._w.nav_toggle_btn)
        v.addLayout(self._w._nav_toggle_row)

        self._w._nav_brand = QLabel(APP_NAME)
        self._w._nav_brand.setProperty("role", "title")
        self._w._nav_brand.setWordWrap(True)
        v.addWidget(self._w._nav_brand)
        v.addSpacing(10)

        self._w.nav_list = NavRailList()
        self._w.nav_list.setObjectName("navList")
        self._w.nav_list.setFrameShape(QListWidget.NoFrame)
        self._w.nav_list.setIconSize(QSize(18, 18))
        self._w.nav_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self._w._nav_delegate = NavRailDelegate(self._w.nav_list)
        self._w.nav_list.setItemDelegate(self._w._nav_delegate)

        self._w._nav_rows = {}
        for row, (name, icon_name, label) in enumerate(_NAV_ITEMS):
            item = QListWidgetItem(tr(label, "MainWindow"))
            item.setToolTip(tr(label, "MainWindow"))  # the only label left when the rail is collapsed
            item.setData(Qt.UserRole, name)
            item.setData(Qt.UserRole + 1, icon_name)
            self._w.nav_list.addItem(item)
            self._w._nav_rows[name] = row

        v.addWidget(self._w.nav_list, 1)

        self._w._nav_collapsed = False
        self._w._nav_user_choice = self._w.settings.get(
            "nav_collapsed"
        )  # True / False once the user picked, else automatic
        self._w.installEventFilter(_NavAutoCollapse(self._w))
        self._w._set_nav_collapsed(bool(self._w._nav_user_choice), remember=False)

        self._w._refresh_nav_icons()
        ui_kit.theme_changed().connect(self._w._refresh_nav_icons)
        ui_kit.theme_changed().connect(self._w._refresh_tool_card_icons)
        return sidebar

    def _set_nav_collapsed(self, collapsed: bool, remember: bool = False) -> None:
        """Show the navigation rail as icons only (or with names). ``remember`` keeps the user's own choice."""
        self._w._nav_collapsed = bool(collapsed)
        if remember:
            self._w._nav_user_choice = self._w._nav_collapsed
            self._w.settings["nav_collapsed"] = self._w._nav_collapsed
        self._w._sidebar.setFixedWidth(self._w.NAV_NARROW if collapsed else self._w.NAV_WIDE)
        self._w._nav_brand.setVisible(not collapsed)
        # Collapsed: centred like the rail icons. Expanded: its centre sits over the row icons (2 + 16 + 9 px in).
        row = self._w._nav_toggle_row
        row.setAlignment(self._w.nav_toggle_btn, Qt.AlignHCenter if collapsed else Qt.AlignLeft)
        row.setContentsMargins(0 if collapsed else 9, 0, 0, 0)
        self._w.nav_list.setProperty("collapsed", self._w._nav_collapsed)
        self._w.nav_list.viewport().update()
        tip = (
            tr("Show the navigation names", "MainWindow")
            if collapsed
            else tr("Collapse the navigation to icons", "MainWindow")
        )
        self._w.nav_toggle_btn.setToolTip(tip)
        self._w.nav_toggle_btn.setAccessibleName(tip)
        self._w._refresh_nav_toggle_icon()

    def _refresh_nav_toggle_icon(self) -> None:
        """A side-panel icon that shows what the click will do: close the names, or open them."""
        name = "panel-left-open" if self._w._nav_collapsed else "panel-left-close"
        pixmap = icons.pixmap(name, ui_kit.palette()["fg"], 20, 2)
        self._w.nav_toggle_btn.setIcon(QIcon(pixmap))

    def _auto_collapse_nav(self, width: int) -> None:
        """Follow the window width until the user has chosen: a narrow window gets the icon-only rail."""
        if self._w._nav_user_choice is None:
            narrow = width < self._w.NAV_AUTO_COLLAPSE_BELOW
            if narrow != self._w._nav_collapsed:
                self._w._set_nav_collapsed(narrow, remember=False)

    def _add_torrent_history(self, entry: HistoryEntry) -> None:
        """A finished torrent goes to History once (same name and folder is not added twice)."""
        for old in self._w.history_widget.history:
            if (
                old.get("format") == "Torrent"
                and old.get("title") == entry.get("title")
                and old.get("folder") == entry.get("folder")
            ):
                return
        self._w.history_widget.add_entry(entry)

    def _queue_feed_items(self, urls: list, folder: str) -> None:
        """New items of a "videos and audio" RSS feed go to the normal download queue (same URL rules as pasting)."""
        from ui.system.qt_bridge import WindowBackend

        try:
            WindowBackend(self._w).add_urls([str(u) for u in urls], folder or None)
        except Exception:  # noqa: BLE001 - a feed must never break the window; the items stay unseen only if added
            suppressed.note()

    def _show_torrent_in_history(self, name: str) -> None:
        self._w._show_page("history")
        self._w.history_widget.search_edit.setText(name)

    def _show_page(self, name: str) -> None:
        row = self._w._nav_rows.get(name)
        if row is not None:
            self._w.nav_list.setCurrentRow(row)
        if name == "settings" and hasattr(self._w, "settings_tabs"):
            self._w._refresh_settings_marks()  # the dots reflect what was changed since the last visit

    def _update_page_title(self, row: int) -> None:
        """The top bar names the current page (one shared header instead of a title row per page)."""
        if 0 <= row < len(_NAV_ITEMS):
            title = tr(_NAV_ITEMS[row][2], "MainWindow")
            self._w.topbar_context_label.setText(title)
            self._w.pages.setAccessibleName(title)

    def _refresh_nav_icons(self, *_args) -> None:
        palette = ui_kit.palette()
        for row in range(self._w.nav_list.count()):
            item = self._w.nav_list.item(row)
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
        self._w._nav_delegate.set_colors(palette["accent"], palette["accent_fg"])
        if hasattr(self._w, "nav_toggle_btn"):
            self._w._refresh_nav_toggle_icon()
        self._w.nav_list.viewport().update()

    def _refresh_tool_card_icons(self, *_args) -> None:
        """Re-tint the Tools page card-header icons for the current theme."""
        if not self._w._tool_card_icons:
            return
        palette = ui_kit.palette()
        for label, icon_name in self._w._tool_card_icons:
            label.setPixmap(icons.pixmap(icon_name, palette["accent"], 22, 2))

    def _refresh_nav_badge(self) -> None:
        counts = self._w.queue_manager.summary_counts()
        badge = counts["active"] + counts["queued"]
        self._w._nav_delegate.set_badge(self._w._nav_rows["queue"], badge)
        torrents = self._w._torrent_activity()
        self._w._nav_delegate.set_badge(self._w._nav_rows["torrents"], torrents["active"] + torrents["queued"])
        self._w.nav_list.viewport().update()
        strip = getattr(self._w, "active_strip", None)
        if strip is not None:
            if counts["active"] or counts["queued"]:
                strip.setText(
                    tr("{active} downloading, {queued} waiting. View Downloads", "MainWindow").format(
                        active=counts["active"], queued=counts["queued"]
                    )
                )
                strip.setVisible(True)
            else:
                strip.setVisible(False)

    def _build_top_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("topBar")
        bar.setFixedHeight(max(48, self._w.fontMetrics().height() + 22))

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 6, 16, 6)
        layout.setSpacing(8)

        self._w.topbar_context_label = QLabel("")
        self._w.topbar_context_label.setProperty("role", "titleLarge")
        layout.addWidget(self._w.topbar_context_label)

        # PART 2: private-session indicator. Visible only when the
        # download page's "Private download" checkbox is on. Provides
        # a one-click "wipe this session" action that clears the
        # developer log box and empties the URL box — the two
        # session-scoped stores that can carry private titles/paths.
        self._w._private_session_chip = QLabel(
            tr("\U0001f512 Private session", "MainWindow"),
        )
        self._w._private_session_chip.setProperty("role", "chip")
        self._w._private_session_chip.setToolTip(
            tr(
                "New downloads will save to a hidden folder and skip history / stats.",
                "MainWindow",
            )
        )
        self._w._private_session_chip.setVisible(False)
        layout.addWidget(self._w._private_session_chip)

        self._w._wipe_session_btn = QPushButton(
            tr("Wipe this session", "MainWindow"),
        )
        self._w._wipe_session_btn.setProperty("variant", "text")
        self._w._wipe_session_btn.setToolTip(
            tr(
                "Clear the URL box and the developer log for this session. History and settings are not touched.",
                "MainWindow",
            )
        )
        self._w._wipe_session_btn.clicked.connect(self._w._wipe_private_session)
        self._w._wipe_session_btn.setVisible(False)
        layout.addWidget(self._w._wipe_session_btn)

        layout.addStretch(1)

        self._w.paste_link_btn = ui_kit.IconPushButton(
            tr("Paste link", "MainWindow"),
            "clipboard-paste",
            "tonal",
        )
        self._w.paste_link_btn.setToolTip(
            tr("Paste the first link from your clipboard", "MainWindow"),
        )
        # Item 6: an icon+label button whose meaning depends on
        # "clipboard" context. The visible label is "Paste link",
        # which a screen reader would read literally; the accessible
        # name spells out that it reads from the system clipboard so
        # a blind user knows where the data comes from.
        self._w.paste_link_btn.setAccessibleName(
            tr("Paste link from clipboard", "MainWindow"),
        )
        self._w.paste_link_btn.clicked.connect(self._w._paste_link_from_clipboard)
        layout.addWidget(self._w.paste_link_btn)

        return bar

    def _paste_link_from_clipboard(self) -> None:
        try:
            text = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            text = ""
        if not text.strip():
            self._w._toast(tr("Clipboard is empty.", "MainWindow"), "info")
            return
        candidates = self._w._extract_url_candidates(text)
        accepted = [url for url in candidates if self._w._url_allowed(url)]
        if not accepted:
            self._w._toast(tr("No links found in the clipboard.", "MainWindow"), "info")
            return
        for url in accepted:
            self._w._insert_url_line(url)
        self._w._show_page("download")
        self._w.url_text.setFocus()
        self._w._toast(
            tr("Pasted {count} link(s) from the clipboard.", "MainWindow").format(count=len(accepted)),
            "success",
        )

    def _page_header(self, text: str) -> QLabel:
        header = QLabel(text)
        header.setProperty("role", "header")
        return header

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

        # Phase 6: dynamic banner host. Missing-tool, network-failure,
        # and folder problems appear here, above the URL box, where the
        # user sees them without a modal stealing focus. Widget is kept
        # empty until a banner is added, so it takes no vertical space
        # in the common case.
        self._w._banner_host_widget = QWidget()
        self._w._banner_host = QVBoxLayout(self._w._banner_host_widget)
        self._w._banner_host.setContentsMargins(0, 0, 0, 0)
        self._w._banner_host.setSpacing(6)
        layout.addWidget(self._w._banner_host_widget)

        # What is running right now, with a way to the Downloads page; hidden when nothing is.
        self._w.active_strip = QPushButton("")
        self._w.active_strip.setProperty("variant", "tonal")
        self._w.active_strip.setAccessibleName(tr("Running downloads, open Downloads", "MainWindow"))
        self._w.active_strip.setVisible(False)
        self._w.active_strip.clicked.connect(lambda: self._w._show_page("queue"))
        layout.addWidget(self._w.active_strip, 0, Qt.AlignLeft)

        layout.addWidget(self._w._build_url_box())

        choice_row = FlowLayout(h_spacing=8, v_spacing=6)  # wraps instead of forcing a horizontal scrollbar
        self._w._download_as_label = QLabel(tr("Download as", "MainWindow"))
        choice_row.addWidget(self._w._download_as_label)
        self._w.media_type_combo = QComboBox()
        self._w.media_type_combo.addItem(tr("Video", "MainWindow"), "video")
        self._w.media_type_combo.addItem(tr("Audio only", "MainWindow"), "audio")
        self._w.media_type_combo.currentIndexChanged.connect(self._w._on_media_type_choice_changed)
        self._w.media_type_combo.setAccessibleName(
            tr("Download as", "MainWindow"),
        )
        choice_row.addWidget(self._w.media_type_combo)

        self._w._profile_label = QLabel(tr("Profile", "MainWindow"))
        choice_row.addWidget(self._w._profile_label)
        self._w.download_preset_combo = QComboBox()
        self._w.download_preset_combo.addItem(tr("Recommended", "MainWindow"), "")
        for preset in QUALITY_PRESETS:
            self._w.download_preset_combo.addItem(preset, preset)
        self._w._refresh_download_profile_combo()
        self._w.download_preset_combo.currentIndexChanged.connect(self._w._on_download_preset_changed)
        self._w.download_preset_combo.setAccessibleName(
            tr("Download profile", "MainWindow"),
        )
        self._w.download_preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._w.download_preset_combo.setMinimumContentsLength(18)
        choice_row.addWidget(self._w.download_preset_combo)
        save_profile_btn = QPushButton(tr("Save profile...", "MainWindow"))
        save_profile_btn.setProperty("variant", "text")
        save_profile_btn.clicked.connect(self._w._save_download_profile)
        choice_row.addWidget(save_profile_btn)
        manage_profiles_btn = QPushButton(tr("Manage", "MainWindow"))
        manage_profiles_btn.setProperty("variant", "text")
        manage_profiles_btn.clicked.connect(self._w._manage_download_profiles)
        choice_row.addWidget(manage_profiles_btn)
        # Item 50: set the currently-selected profile as the default for
        # the selected link's host. Visible only when one card is
        # selected (see _on_selection_changed) so it's not a dead
        # control in the empty state.
        self._w.set_site_default_btn = QPushButton(tr("Default for site", "MainWindow"))
        self._w.set_site_default_btn.setProperty("variant", "text")
        self._w.set_site_default_btn.setToolTip(
            tr(
                "Save the current profile as the default for this link's host. "
                "It's applied automatically when queuing other links from that site.",
                "MainWindow",
            )
        )
        self._w.set_site_default_btn.clicked.connect(self._w._set_site_default_for_selected)
        self._w.set_site_default_btn.setVisible(False)
        choice_row.addWidget(self._w.set_site_default_btn)
        self._w.level_switch = make_level_switch(self._w.settings.get("ui_level"))
        self._w.level_switch.valueChanged.connect(self._w._on_ui_level_changed)
        choice_row.addWidget(self._w.level_switch)
        layout.addLayout(choice_row)

        # ---- Phase 3: link cards -----------------------------------
        self._w._link_cards_frame = QFrame()
        self._w._link_cards_frame.setObjectName("linkCardsFrame")
        self._w._link_cards_frame.setFrameShape(QFrame.NoFrame)
        self._w._link_cards_frame.setVisible(False)
        self._w._link_cards_layout = QVBoxLayout(self._w._link_cards_frame)
        self._w._link_cards_layout.setContentsMargins(0, 0, 0, 0)
        self._w._link_cards_layout.setSpacing(8)
        layout.addWidget(self._w._link_cards_frame)

        # ---- Phase 3: shared format controls -----------------------
        format_row = FlowLayout(h_spacing=8, v_spacing=6)
        self._w._format_summary_label = _muted(tr("Add a link to choose its format", "MainWindow"))
        format_row.addWidget(self._w._format_summary_label)
        self._w.apply_to_all_btn = QPushButton(tr("Apply to all", "MainWindow"))
        self._w.apply_to_all_btn.setProperty("variant", "text")
        self._w.apply_to_all_btn.setVisible(False)
        self._w.apply_to_all_btn.clicked.connect(self._w._apply_selected_format_to_all)
        format_row.addWidget(self._w.apply_to_all_btn)
        advanced_options_btn = QPushButton(tr("Advanced options...", "MainWindow"))
        advanced_options_btn.setProperty("variant", "text")
        advanced_options_btn.clicked.connect(self._w._open_advanced_options)
        format_row.addWidget(advanced_options_btn)
        self._w.simple_picker = SimpleFormatPicker()
        self._w.simple_picker.qualityChanged.connect(self._w._on_simple_quality)
        self._w.simple_picker.containerChanged.connect(self._w._on_simple_container)
        layout.addWidget(self._w.simple_picker)
        layout.addLayout(format_row)
        self._w._advanced_only_widgets = [
            self._w._profile_label,
            self._w.download_preset_combo,
            save_profile_btn,
            manage_profiles_btn,
            advanced_options_btn,
            self._w._format_summary_label,
        ]
        self._w._simple_syncing = False
        self._w._file_mode = False
        # Everything that only makes sense for video and audio; hidden while every link is a plain file.
        self._w._media_only_widgets = [
            self._w._download_as_label,
            self._w.media_type_combo,
            self._w._profile_label,
            self._w.download_preset_combo,
            save_profile_btn,
            manage_profiles_btn,
            self._w.set_site_default_btn,
            self._w.simple_picker,
            self._w.apply_to_all_btn,
            advanced_options_btn,
        ]
        self._w._apply_ui_level(self._w.settings.get("ui_level"))
        self._w._recent_commands = []
        raw_options.set_active(self._w.settings.get("raw_ydl_options", ""))
        layout.addWidget(self._w._build_folder_box())
        layout.addStretch(1)

        page_layout.addWidget(scroll, 1)

        # ---- Phase 3: sticky download bar ---------------------------
        sticky = QFrame()
        sticky.setObjectName("downloadStickyBar")
        sticky_layout = QHBoxLayout(sticky)
        sticky_layout.setContentsMargins(18, 10, 18, 10)
        sticky_layout.setSpacing(10)

        self._w.private_mode_check = QCheckBox(tr("Private download", "MainWindow"))
        self._w.private_mode_check.setToolTip(
            tr(
                "Saves to a hidden folder and excludes this download from history and statistics.",
                "MainWindow",
            )
        )
        sticky_layout.addWidget(self._w.private_mode_check)

        self._w._sticky_summary = QLabel("")
        self._w._sticky_summary.setProperty("role", "muted")
        sticky_layout.addWidget(self._w._sticky_summary)

        self._w.package_edit = QLineEdit()
        self._w.package_edit.setPlaceholderText(tr("Package name (optional)", "MainWindow"))
        self._w.package_edit.setToolTip(
            tr(
                "Name this batch to save it in its own folder and group it in the queue. Leave empty for the usual "
                "behaviour.",
                "MainWindow",
            )
        )
        self._w.package_edit.setMaxLength(80)
        self._w.package_edit.setClearButtonEnabled(True)
        self._w.package_edit.setMaximumWidth(220)
        self._w.package_edit.setVisible(
            self._w.settings.get("ui_level") != "simple"
        )  # appears with 2+ links in Simple mode
        sticky_layout.addWidget(self._w.package_edit)

        sticky_layout.addStretch(1)

        self._w.add_selected_btn = ui_kit.IconPushButton(tr("Download selected", "MainWindow"), "download", "tonal")
        self._w.add_selected_btn.setVisible(False)
        self._w.add_selected_btn.setToolTip(tr("Queue only the links whose box is ticked", "MainWindow"))
        self._w.add_selected_btn.clicked.connect(self._w._download_selected)
        sticky_layout.addWidget(self._w.add_selected_btn)

        self._w.add_all_btn = ui_kit.IconPushButton(
            tr("Download", "MainWindow"),
            "download",
            "accent",
        )
        self._w.add_all_btn.setEnabled(False)
        self._w.add_all_btn.clicked.connect(self._w._add_all_to_queue)
        sticky_layout.addWidget(self._w.add_all_btn)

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
        v.addWidget(self._w._card_title(tr("Add links", "MainWindow")))

        self._w.url_text = UrlDropTextEdit()
        self._w.url_text.setFixedHeight(90)
        self._w.url_text.setPlaceholderText(
            tr(
                "Paste one or more links, one per line, or drop them here. For a file link you can add its SHA-256 after it to verify the download.",
                "MainWindow",
            )
        )
        self._w.url_text.textChanged.connect(self._w._schedule_scan)
        self._w.url_text.setContextMenuPolicy(Qt.CustomContextMenu)
        self._w.url_text.customContextMenuRequested.connect(self._w._show_url_context_menu)
        v.addWidget(self._w.url_text)

        # Phase 3: the three competing buttons (Clean / Preview / Rules)
        # collapse into one labelled overflow menu.
        tools_row = QHBoxLayout()
        self._w._url_tools_btn = QToolButton()
        self._w._url_tools_btn.setText(tr("URL tools", "MainWindow"))
        self._w._url_tools_btn.setPopupMode(QToolButton.InstantPopup)
        tools_menu = QMenu(self._w._url_tools_btn)
        tools_menu.addAction(tr("Clean URL List", "MainWindow"), self._w._clean_url_list)
        tools_menu.addAction(tr("Preview / Normalize...", "MainWindow"), self._w._preview_urls)
        tools_menu.addAction(tr("URL Allow/Block Rules...", "MainWindow"), self._w._manage_url_rules)
        tools_menu.addSeparator()
        # Phase 5 item 11: build a yt-dlp search expression. The result
        # is a ytsearchN: pseudo-URL that goes into the box like any
        # other link; yt-dlp expands it to a playlist of results.
        tools_menu.addAction(
            tr("Search sites...", "MainWindow"),
            self._w._open_search_sites_dialog,
        )
        tools_menu.addAction(
            tr("Grab links from a page...", "MainWindow"),
            self._w._open_site_grabber,
        )
        tools_menu.addSeparator()
        tools_menu.addAction(tr("Clear all links", "MainWindow"), self._w._clear_urls)
        self._w._url_tools_btn.setMenu(tools_menu)
        tools_row.addWidget(self._w._url_tools_btn)
        tools_row.addStretch(1)
        v.addLayout(tools_row)

        self._w._url_status_label = _muted("")
        v.addWidget(self._w._url_status_label)
        self._w._torrent_links_btn = QPushButton("")
        self._w._torrent_links_btn.setAccessibleName(tr("Send torrent links to the Torrents page", "MainWindow"))
        self._w._torrent_links_btn.setVisible(False)
        self._w._torrent_links_btn.clicked.connect(self._w._send_torrent_links)
        v.addWidget(self._w._torrent_links_btn, 0, Qt.AlignLeft)

        return box

    def _build_folder_box(self) -> QGroupBox:
        box = QGroupBox()
        outer = QVBoxLayout(box)
        outer.addWidget(self._w._card_title(tr("Save location", "MainWindow")))
        row = QHBoxLayout()
        outer.addLayout(row)

        self._w.folder_edit = QLineEdit(self._w.settings.get("folder", str(Path.home() / "Downloads")))
        self._w.folder_edit.setAccessibleName(tr("Save location", "MainWindow"))
        row.addWidget(self._w.folder_edit, 1)

        browse_btn = ui_kit.IconPushButton(
            tr("Browse...", "MainWindow"),
            "folder-open",
            None,
        )
        browse_btn.setAccessibleName(tr("Browse for the save location", "MainWindow"))
        browse_btn.clicked.connect(self._w._browse_folder)
        row.addWidget(browse_btn)

        return box

    def _build_queue_page(self) -> QWidget:
        self._w.queue_widget = QueueWidget(self._w.queue_manager, lambda: self._w.dark_mode)
        self._w.queue_widget.open_folder_requested.connect(self._w._open_save_folder)
        self._w.queue_widget.fix_action_requested.connect(self._w._on_fix_action)
        # Item 47: report export from the Queue page's More menu.
        self._w.queue_widget.report_export_requested.connect(
            self._w._export_queue_report,
        )
        # Phase 4: let queue cards reuse the same thumbnail cache the
        # Download page populates - a video whose card has a thumbnail on
        # the Download page gets the same image in the queue.
        self._w.queue_widget.thumbnail_provider = self._w._thumbnail_for_url
        return self._w.queue_widget

    def _thumbnail_for_url(self, url: str):
        """Thumbnail lookup for QueueWidget. Returns a QPixmap or None;
        None just means the queue card keeps its placeholder."""
        return self._w._thumbnail_cache.get(url)

    def _build_torrents_page(self) -> QWidget:
        from core.downloads import torrent as torrent_core
        from ui.pages.torrents import TorrentsPage

        self._w.torrents_page = TorrentsPage(torrent_core.hub(), lambda: self._w.folder_edit.text().strip())
        self._w.torrents_page.message.connect(lambda text: self._w.statusBar().showMessage(text, 5000))
        self._w.torrents_page.torrent_finished.connect(
            lambda name: self._w._toast(tr("Torrent finished: {name}", "MainWindow").format(name=name), "success")
        )
        if torrent_core.available() and torrent_core.has_saved_torrents():
            QTimer.singleShot(0, self._w.torrents_page.engine)  # carry on with last session's torrents
        return self._w.torrents_page

    def _build_feeds_page(self) -> QWidget:
        from ui.pages.feeds_page import FeedsPage

        self._w.feeds_page = FeedsPage(lambda: self._w.torrents_page.rss_check(True))
        return self._w.feeds_page

    def _build_history_page(self) -> QWidget:
        self._w.history_widget = HistoryWidget()
        self._w.history_widget.redownload_requested.connect(self._w._redownload_from_history)
        self._w.history_widget.history_action_requested.connect(self._w._handle_history_action)
        self._w.history_widget.history_cleared.connect(self._w._offer_history_undo)
        return self._w.history_widget
