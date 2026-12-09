"""Torrents page (Qt side of ``core/downloads/torrent.py``). The dialogs are in ``torrent_dialogs``, the small widgets in
``torrent_widgets``; both are re-exported here."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import tr
from core.downloads import torrent as T
from core.net import rss
from core.utils import format_size, open_folder
from ui.pages.torrent_dialogs import (  # noqa: F401
    MULTILINE_KEYS,
    PATH_KEYS,
    SETTING_UI,
    TAB_ORDER,
    ZERO_MEANS_OFF,
    AddTorrentDialog,
    ChooseFilesDialog,
    CreateTorrentDialog,
    FeedEditDialog,
    RssDialog,
    TorrentSettingsDialog,
    _CreateWorker,
)
from ui.pages.torrent_widgets import (  # noqa: F401
    COLUMNS,
    FILTER_STATES,
    ID_ROLE,
    PRIORITY_CHOICES,
    SORT_ROLE,
    STATE_FILTERS,
    PieceMap,
    ProgressDelegate,
    _SortItem,
    bytes_text,
    clock_text,
    rate_text,
    when_text,
)
from ui.toolkit import kit as ui_kit
from ui.toolkit.kit import ChipGroup


class TorrentsPage(QWidget):
    """Torrent list on top, details below, and the controls a torrent client has."""

    rss_found = Signal(list)  # [(feed, new items)] from the background check
    message = Signal(str)  # something short to show in the status bar
    torrent_finished = Signal(str)  # name, for a notification
    history_entry = Signal(dict)  # a finished torrent, for the History page
    show_in_history = Signal(str)  # a torrent's name, to look it up on the History page
    _add_done = Signal(object)  # (outcomes, options, callback) from the background add

    def __init__(self, hub, default_folder=lambda: "", parent: QWidget | None = None):
        super().__init__(parent)
        self.hub = hub
        self._default_folder = default_folder
        self._rows: dict[str, int] = {}
        self._row_info: dict[str, dict] = {}
        self._asking = False
        self._deferred: set = set()  # magnet torrents whose file choice was postponed this session
        self._closing = False
        self._rss_path = None
        self.background_adds = True  # links to .torrent files are fetched off the UI thread (tests may turn it off)
        from core.base import update_stats

        self.record_stats = update_stats  # tests replace this
        self._last_detail = 0.0
        self._unavailable = not T.available()
        self._build()
        self._add_done.connect(self._on_add_done)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        if not self._unavailable:
            self.timer.start()

    # -- building --------------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 8)
        self.setObjectName("torrentsPage")
        title = QLabel(tr("Torrents", "Torrents"))
        title.setProperty("role", "title")
        outer.addWidget(title)
        self.missing = QLabel(
            tr(
                "BitTorrent needs the libtorrent package. Install it with:  pip install libtorrent  and restart the app.",
                "Torrents",
            )
        )
        self.missing.setWordWrap(True)
        self.missing.setVisible(self._unavailable)
        self.missing.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outer.addWidget(self.missing)

        bar = ui_kit.FlowLayout(h_spacing=8, v_spacing=6)  # wraps instead of squeezing the labels
        self.buttons: dict[str, QPushButton] = {}
        # One primary action, the selection actions, and a More menu for the rest. Every button stays in
        # `self.buttons` (hidden ones are driven by the menu) so code and tests keep one place to look.
        shown = ("add", "resume", "pause", "remove")
        for key, text, tip in (
            ("add", "Add torrent", "Add magnet links or .torrent files"),
            ("create", "Create...", "Make a .torrent for a file or folder"),
            ("resume", "Resume", "Start the selected torrents"),
            ("pause", "Pause", "Pause the selected torrents"),
            ("stopseed", "Stop seeding", "Stop the selected finished torrents from seeding"),
            ("force", "Force start", "Start now, ignoring the queue limits"),
            ("remove", "Remove...", "Remove the selected torrents"),
            ("recheck", "Recheck", "Check the files on disk again"),
            ("alt", "Alt speed", "Switch the alternative speed limits"),
            ("rss", "RSS...", "Feeds that add torrents automatically"),
            ("settings", "Settings...", "All torrent settings"),
        ):
            btn = ui_kit.IconPushButton(
                tr(text, "Torrents"), "plus" if key == "add" else None, "accent" if key == "add" else None, 16
            )
            btn.setToolTip(tr(tip, "Torrents"))
            btn.setAccessibleName(tr(text.rstrip("."), "Torrents"))
            if key == "alt":
                btn.setCheckable(True)
            self.buttons[key] = btn
            if key in shown:
                bar.addWidget(btn)
            else:
                btn.setParent(self)
                btn.setVisible(False)
        self.more_btn = QToolButton()
        self.more_btn.setText(tr("More", "Torrents"))
        self.more_btn.setPopupMode(QToolButton.InstantPopup)
        self.more_btn.setAccessibleName(tr("More torrent actions", "Torrents"))
        more_menu = QMenu(self.more_btn)
        self.more_actions: dict[str, QAction] = {}
        for key in ("force", "stopseed", "recheck", None, "create", "alt", "rss", "settings"):
            if key is None:
                more_menu.addSeparator()
                continue
            src = self.buttons[key]
            act = more_menu.addAction(src.text())
            act.setToolTip(src.toolTip())
            act.triggered.connect(lambda _c=False, bt=src: bt.click())
            if key == "alt":
                act.setCheckable(True)
                src.toggled.connect(lambda on, a=act: (a.blockSignals(True), a.setChecked(on), a.blockSignals(False)))
            self.more_actions[key] = act
        self.more_btn.setMenu(more_menu)
        bar.addWidget(self.more_btn)
        self.filter_combo = QComboBox()
        for name in STATE_FILTERS:
            self.filter_combo.addItem(tr(name, "Torrents"), name)
        self.filter_combo.setAccessibleName(tr("Show torrents that are", "Torrents"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("Search torrents", "Torrents"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(200)
        self.filter_combo.setVisible(False)  # the chips below drive it, so existing code keeps one source of truth
        bar.addWidget(self.search_edit)
        outer.addLayout(bar)
        self.filter_chips = ChipGroup(exclusive=True)
        for name in STATE_FILTERS:
            self.filter_chips.addChip(name, tr(name, "Torrents"))
        self.filter_chips.setValue("All")
        self.filter_chips.valueChanged.connect(self._on_filter_chip)
        self.filter_combo.currentIndexChanged.connect(self._sync_filter_chip)
        outer.addWidget(self.filter_chips)

        self.empty_state = ui_kit.EmptyState(
            "download",
            tr("No torrents yet", "Torrents"),
            tr("Add a magnet link or a .torrent file to start. You can also drop them on the window.", "Torrents"),
            tr("Add magnet link", "Torrents"),
            self.add_dialog,
        )
        self.open_file_btn = ui_kit.IconPushButton(tr("Open .torrent file", "Torrents"), variant="text")
        self.open_file_btn.clicked.connect(self._open_torrent_files)
        self.empty_state.layout().addWidget(self.open_file_btn, 0, Qt.AlignCenter)
        outer.addWidget(self.empty_state, 1)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c[0], "Torrents") for c in COLUMNS])
        self.table.setAccessibleName(tr("Torrents", "Torrents"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.setItemDelegateForColumn(3, ProgressDelegate(self.table))
        header = self.table.horizontalHeader()
        header.setSectionsMovable(True)
        for i, (_n, _k, width) in enumerate(COLUMNS):
            self.table.setColumnWidth(i, width)
        header.setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        split.addWidget(self.table)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("torrentTabs")
        self.tabs.setAccessibleName(tr("Details of the selected torrent", "Torrents"))
        self._build_general()
        self._build_trackers()
        self._build_peers()
        self._build_content()
        self._build_options()
        split.addWidget(self.tabs)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        # Dragging the divider resizes smoothly and stops at a usable size. Without these the details either snapped
        # shut or jumped fully open, because a pane may collapse and the divider was a thin line that was hard to grab.
        split.setChildrenCollapsible(False)
        split.setOpaqueResize(True)
        split.setHandleWidth(9)
        split.setObjectName("torrentSplit")
        self.table.setMinimumHeight(110)
        self.tabs.setMinimumHeight(130)
        self.tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.split = split
        outer.addWidget(split, 1)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        outer.addWidget(self.status_label)

        b = self.buttons
        b["add"].clicked.connect(self.add_dialog)
        b["create"].clicked.connect(self.create_dialog)
        b["resume"].clicked.connect(lambda: self._each("resume"))
        b["pause"].clicked.connect(lambda: self._each("pause"))
        b["stopseed"].clicked.connect(lambda: self._each("stop-seeding"))
        b["force"].clicked.connect(lambda: self._each("force-start"))
        b["recheck"].clicked.connect(lambda: self._each("recheck"))
        b["remove"].clicked.connect(self.remove_selected)
        b["alt"].clicked.connect(self._toggle_alt)
        b["settings"].clicked.connect(self.settings_dialog)
        b["rss"].clicked.connect(self.rss_dialog)
        self.rss_found.connect(self._on_rss_found)
        self._rss_busy = False
        self.rss_timer = QTimer(self)
        self.rss_timer.setInterval(60_000)
        self.rss_timer.timeout.connect(lambda: self.rss_check(False))
        if not self._unavailable:
            self.rss_timer.start()
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.filter_combo.currentIndexChanged.connect(self._apply_filter)
        self.search_edit.textChanged.connect(self._apply_filter)
        self.tabs.currentChanged.connect(lambda _i: self._refresh_detail(force=True))
        for key in (
            "resume",
            "pause",
            "stopseed",
            "force",
            "remove",
            "recheck",
            "add",
            "create",
            "alt",
            "rss",
            "settings",
        ):
            b[key].setEnabled(not self._unavailable or key == "settings")
            if key in self.more_actions:
                self.more_actions[key].setEnabled(b[key].isEnabled())
        self._update_actions()
        self._update_empty_state()

    def _open_torrent_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, tr("Open .torrent file", "Torrents"), "", tr("Torrent files (*.torrent);;All files (*)", "Torrents")
        )
        if files:
            self.add_dialog(files)

    def _update_empty_state(self) -> None:
        """Show the first-run message instead of an empty table while nothing is listed."""
        empty = self.table.rowCount() == 0 and not self._unavailable
        self.empty_state.setVisible(empty)
        self.split.setVisible(not empty)
        self.filter_chips.setVisible(not empty)
        self.search_edit.setVisible(not empty)

    def _build_general(self) -> None:
        """Progress and piece map on top, then two columns: how the transfer is going, and what the torrent is."""
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(8, 8, 8, 8)
        self.general_hint = QLabel(tr("Select a torrent to see its details.", "Torrents"))
        self.general_hint.setProperty("role", "muted")
        outer.addWidget(self.general_hint)
        self.general_body = QWidget()
        body = QVBoxLayout(self.general_body)
        body.setContentsMargins(0, 0, 0, 0)
        self.general_progress = QProgressBar()
        self.general_progress.setRange(0, 1000)
        self.general_progress.setTextVisible(False)
        self.general_progress.setAccessibleName(tr("Progress", "Torrents"))
        body.addWidget(self.general_progress)
        self.piece_bar = PieceMap()
        body.addWidget(self.piece_bar)
        columns = QHBoxLayout()
        columns.setSpacing(32)
        self.general: dict[str, QLabel] = {}
        self._general_rows: dict[str, tuple] = {}
        groups = (
            (
                tr("Transfer", "Torrents"),
                (
                    ("state", "Status"),
                    ("done", "Downloaded"),
                    ("uploaded", "Uploaded"),
                    ("ratio", "Share ratio"),
                    ("availability", "Availability"),
                    ("time", "Time active"),
                    ("error", "Error"),
                ),
            ),
            (
                tr("Torrent", "Torrents"),
                (
                    ("name", "Name"),
                    ("save_path", "Saved in"),
                    ("size", "Size"),
                    ("pieces", "Pieces"),
                    ("added", "Added"),
                    ("completed", "Completed"),
                    ("hash", "Info hash"),
                    ("comment", "Comment"),
                ),
            ),
        )
        for title, rows in groups:
            column = QVBoxLayout()
            column.setSpacing(6)
            heading = QLabel(title)
            heading.setProperty("role", "section")
            heading.setStyleSheet("font-weight: 600;")
            column.addWidget(heading)
            form = QFormLayout()
            form.setLabelAlignment(Qt.AlignRight | Qt.AlignTop)
            form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
            form.setHorizontalSpacing(14)
            form.setVerticalSpacing(6)
            for key, label in rows:
                value = QLabel("")
                value.setTextFormat(Qt.PlainText)  # a torrent's name and comment come from strangers
                value.setTextInteractionFlags(Qt.TextSelectableByMouse)
                value.setWordWrap(True)
                caption = QLabel(tr(label, "Torrents"))
                caption.setProperty("role", "muted")
                caption.setBuddy(value)
                self.general[key] = value
                self._general_rows[key] = (caption, value)
                form.addRow(caption, value)
            column.addLayout(form)
            column.addStretch(1)
            columns.addLayout(column, 1)
        body.addLayout(columns, 1)
        outer.addWidget(self.general_body, 1)
        self.general_body.setVisible(False)
        self.tabs.addTab(page, tr("General", "Torrents"))

    def _set_general(self, key: str, text: str, hide_empty: bool = False) -> None:
        caption, value = self._general_rows[key]
        value.setText(text)
        visible = bool(text) or not hide_empty
        caption.setVisible(visible)
        value.setVisible(visible)

    def _build_trackers(self) -> None:
        page = QWidget()
        v = QVBoxLayout(page)
        self.trackers_table = QTableWidget(0, 6)
        self.trackers_table.setHorizontalHeaderLabels(
            [tr(c, "Torrents") for c in ("Tracker", "Tier", "Status", "Seeds", "Peers", "Message")]
        )
        self.trackers_table.setAccessibleName(tr("Trackers", "Torrents"))
        self.trackers_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.trackers_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.trackers_table.verticalHeader().setVisible(False)
        self.trackers_table.horizontalHeader().setStretchLastSection(True)
        self.trackers_table.setColumnWidth(0, 300)
        v.addWidget(self.trackers_table, 1)
        row = QHBoxLayout()
        self.tracker_add = QPushButton(tr("Add trackers...", "Torrents"))
        self.tracker_remove = QPushButton(tr("Remove selected", "Torrents"))
        self.tracker_announce = QPushButton(tr("Announce now", "Torrents"))
        for btn in (self.tracker_add, self.tracker_remove, self.tracker_announce):
            row.addWidget(btn)
        row.addStretch(1)
        v.addLayout(row)
        self.tracker_add.clicked.connect(self._add_trackers)
        self.tracker_remove.clicked.connect(self._remove_trackers)
        self.tracker_announce.clicked.connect(lambda: self._each("reannounce"))
        self.tabs.addTab(page, tr("Trackers", "Torrents"))

    def _build_peers(self) -> None:
        page = QWidget()
        v = QVBoxLayout(page)
        self.peers_table = QTableWidget(0, 8)
        self.peers_table.setHorizontalHeaderLabels(
            [
                tr(c, "Torrents")
                for c in ("Address", "Client", "Progress", "Down", "Up", "Connection", "Flags", "Country")
            ]
        )
        self.peers_table.setAccessibleName(tr("Peers", "Torrents"))
        self.peers_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.peers_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.peers_table.verticalHeader().setVisible(False)
        self.peers_table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.peers_table, 1)
        row = QHBoxLayout()
        self.peer_add = QPushButton(tr("Add peer...", "Torrents"))
        self.peer_ban = QPushButton(tr("Ban selected peer", "Torrents"))
        row.addWidget(self.peer_add)
        row.addWidget(self.peer_ban)
        row.addStretch(1)
        v.addLayout(row)
        self.peer_add.clicked.connect(self._add_peer)
        self.peer_ban.clicked.connect(self._ban_peer)
        self.tabs.addTab(page, tr("Peers", "Torrents"))

    def _build_content(self) -> None:
        page = QWidget()
        v = QVBoxLayout(page)
        self.files_tree = QTreeWidget()
        self.files_tree.setHeaderLabels([tr(c, "Torrents") for c in ("File", "Size", "Done", "Priority")])
        self.files_tree.setAccessibleName(tr("Files", "Torrents"))
        self.files_tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        v.addWidget(self.files_tree, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Priority of selected files:", "Torrents")))
        self.priority_combo = QComboBox()
        self.priority_combo.setAccessibleName(tr("Priority of selected files", "Torrents"))
        for name in PRIORITY_CHOICES:
            self.priority_combo.addItem(
                tr(name.capitalize() if name != "skip" else "Do not download", "Torrents"), name
            )
        self.priority_combo.setCurrentIndex(PRIORITY_CHOICES.index("normal"))
        apply_btn = QPushButton(tr("Apply", "Torrents"))
        row.addWidget(self.priority_combo)
        row.addWidget(apply_btn)
        row.addStretch(1)
        v.addLayout(row)
        apply_btn.clicked.connect(self._apply_priority)
        self.tabs.addTab(page, tr("Content", "Torrents"))

    def _build_options(self) -> None:
        page = QWidget()
        form = QFormLayout(page)
        self.opt_down = QSpinBox()
        self.opt_up = QSpinBox()
        for box, name in ((self.opt_down, "Download limit"), (self.opt_up, "Upload limit")):
            box.setRange(0, 10_000_000)
            box.setSuffix(" KiB/s")
            box.setSpecialValueText(tr("Unlimited", "Torrents"))
            box.setAccessibleName(tr(name, "Torrents"))
        self.opt_ratio = QDoubleSpinBox()
        self.opt_ratio.setRange(-2.0, 10000.0)
        self.opt_ratio.setSpecialValueText(tr("Use the general setting", "Torrents"))
        self.opt_ratio.setAccessibleName(tr("Share ratio limit", "Torrents"))
        self.opt_minutes = QSpinBox()
        self.opt_minutes.setRange(-2, 5_256_000)
        self.opt_minutes.setSpecialValueText(tr("Use the general setting", "Torrents"))
        self.opt_minutes.setSuffix(" min")
        self.opt_minutes.setAccessibleName(tr("Seeding time limit", "Torrents"))
        self.opt_conn = QSpinBox()
        self.opt_conn.setRange(0, 100000)
        self.opt_conn.setSpecialValueText(tr("Unlimited", "Torrents"))
        self.opt_conn.setAccessibleName(tr("Connections for this torrent", "Torrents"))
        self.opt_label = QLineEdit()
        self.opt_label.setAccessibleName(tr("Label", "Torrents"))
        self.opt_seq = QCheckBox(tr("Download in order", "Torrents"))
        self.opt_super = QCheckBox(tr("Super seeding", "Torrents"))
        self.opt_stop_done = QCheckBox(tr("Stop as soon as it finishes (do not seed)", "Torrents"))
        form.addRow(tr("Download limit", "Torrents"), self.opt_down)
        form.addRow(tr("Upload limit", "Torrents"), self.opt_up)
        form.addRow(tr("Connections", "Torrents"), self.opt_conn)
        form.addRow(tr("Stop seeding at ratio", "Torrents"), self.opt_ratio)
        form.addRow(tr("Stop seeding after", "Torrents"), self.opt_minutes)
        form.addRow(tr("Label", "Torrents"), self.opt_label)
        form.addRow("", self.opt_stop_done)
        form.addRow("", self.opt_seq)
        form.addRow("", self.opt_super)
        row = QHBoxLayout()
        apply_btn = QPushButton(tr("Apply to this torrent", "Torrents"))
        row.addWidget(apply_btn)
        row.addStretch(1)
        form.addRow("", row)
        note = QLabel(
            tr(
                "For the ratio and time limits, -1 means no limit and the lowest value means use the general setting.",
                "Torrents",
            )
        )
        note.setWordWrap(True)
        form.addRow("", note)
        apply_btn.clicked.connect(self._apply_options)
        self._options_loaded_for = ""
        self.tabs.addTab(page, tr("Options", "Torrents"))

    # -- the engine ---------------------------------------------------------------

    def engine(self):
        if self._closing:
            return None
        try:
            return self.hub.engine()
        except T.TorrentError as exc:
            self.missing.setText(str(exc))
            self.missing.setVisible(True)
            self._unavailable = True
            return None

    def selected_ids(self) -> list[str]:
        ids = []
        for index in self.table.selectionModel().selectedRows():
            item = self.table.item(index.row(), 1)
            ident = item.data(ID_ROLE) if item is not None else None
            if ident:
                ids.append(ident)
        return ids

    def _warn(self, message: str) -> None:
        self.message.emit(message)
        QMessageBox.warning(self, tr("Torrents", "Torrents"), message)

    def _each(self, action: str, data: dict | None = None) -> None:
        engine = self.engine()
        if engine is None:
            return
        errors = []
        for ident in self.selected_ids():
            try:
                T.apply_action(engine, ident, action, data)
            except T.TorrentError as exc:
                errors.append(str(exc))
        if errors:
            self._warn(errors[0])
        self.refresh()

    # -- adding / removing ------------------------------------------------------------

    @staticmethod
    def _is_web(source) -> bool:
        return str(source).strip().lower().startswith(("http://", "https://"))

    def _prepare(self, options: dict):
        opts = dict(options)
        folder = opts.pop("folder", "") or self._default_folder()
        priorities = opts.pop("file_priorities", None)
        return folder, priorities, opts

    @staticmethod
    def _add_all(engine, sources: list[str], folder: str, priorities, opts: dict) -> list:
        """The engine calls only (safe on any thread): [(source, id or None, error text, was already listed)]."""
        outcomes = []
        for source in sources:
            try:
                ident = engine.add(source, folder, file_priorities=priorities if len(sources) == 1 else None, **opts)
                outcomes.append((source, ident, "", bool(getattr(engine, "last_add_was_duplicate", False))))
            except T.TorrentError as exc:
                outcomes.append((source, None, str(exc), False))
        return outcomes

    def _report_add(self, outcomes: list, opts: dict) -> None:
        ids = [o[1] for o in outcomes if o[1] is not None]
        errors = [f"{o[0][:70]}: {o[2]}" for o in outcomes if o[2]]
        repeats = sum(1 for o in outcomes if o[3])
        if errors:
            self._warn("\n".join(errors))
        if ids and opts.get("choose_files") and any(T.is_magnet(o[0]) for o in outcomes):
            self.message.emit(tr("Getting the file list. You can choose files as soon as it arrives.", "Torrents"))
        elif ids:
            self.message.emit(tr("Added {n} torrent(s)", "Torrents").format(n=len(ids) - repeats))
        if repeats:
            self.message.emit(tr("{n} torrent(s) were already in the list", "Torrents").format(n=repeats))
        self.refresh()

    def _add_sync(self, sources: list[str], options: dict) -> list:
        engine = self.engine()
        if engine is None or not sources:
            return []
        folder, priorities, opts = self._prepare(options)
        outcomes = self._add_all(engine, sources, folder, priorities, opts)
        self._report_add(outcomes, opts)
        return outcomes

    def add_sources(self, sources: list[str], **options) -> list[str]:
        """Add links or files; returns the ids that were added. Errors are shown once, together."""
        return [o[1] for o in self._add_sync(sources, options) if o[1] is not None]

    def add_sources_later(self, sources: list[str], done=None, **options) -> bool:
        """Like ``add_sources``, but when a link points at a .torrent file the work runs on a worker thread, so a slow
        site cannot freeze the window. ``done(outcomes)`` is called afterwards. True when something was started or added."""
        engine = self.engine()
        if engine is None or not sources:
            if done is not None and sources:
                done([(s, None, "The torrent engine is not available", False) for s in sources])
            return False
        if not self.background_adds or not any(self._is_web(s) for s in sources):
            outcomes = self._add_sync(sources, options)
            if done is not None:
                done(outcomes)
            return any(o[1] is not None for o in outcomes)
        folder, priorities, opts = self._prepare(options)

        def work() -> None:
            try:
                outcomes = self._add_all(engine, sources, folder, priorities, opts)
            except Exception as exc:  # noqa: BLE001 - report it, never lose the links silently
                outcomes = [(s, None, str(exc), False) for s in sources]
            self._add_done.emit((outcomes, opts, done))

        self.message.emit(tr("Adding {n} torrent(s)...", "Torrents").format(n=len(sources)))
        threading.Thread(target=work, daemon=True, name="mdu-torrent-add").start()
        return True

    def _on_add_done(self, payload) -> None:
        outcomes, opts, done = payload
        self._report_add(outcomes, opts)
        if done is not None:
            done(outcomes)

    def add_dialog(self, sources: list[str] | None = None) -> bool:
        """Show the Add dialog; True when the person pressed OK with something to add."""
        if self.engine() is None:
            return False
        dlg = AddTorrentDialog(
            self._default_folder() or self.hub.settings().get("save_path", ""),
            self,
            sources if isinstance(sources, list) else None,
            label_folders=str(self.hub.settings().get("label_folders", "")),
        )
        try:
            if dlg.exec() == QDialog.Accepted and dlg.sources():
                return self.add_sources_later(dlg.sources(), **dlg.options())
            return False
        finally:
            dlg.deleteLater()

    def create_dialog(self) -> None:
        dlg = CreateTorrentDialog(self)
        dlg.created.connect(self._on_created)
        dlg.exec()
        dlg.deleteLater()

    def _on_created(self, info: dict, seed: bool) -> None:
        self.message.emit(tr("Created {file}", "Torrents").format(file=info["file"]))
        if seed:
            path = Path(info["source_path"])
            self.add_sources([info["file"]], folder=str(path.parent))

    def remove_selected(self) -> None:
        ids = self.selected_ids()
        engine = self.engine()
        if not ids or engine is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("Remove torrents", "Torrents"))
        text = tr("Remove {n} torrent(s)?", "Torrents").format(n=len(ids))
        sharing = sum(1 for i in ids if (self._row_info.get(i) or {}).get("state") == "Seeding")
        if sharing:
            text += "\n" + tr("{n} still seeding; removing stops sharing them.", "Torrents").format(n=sharing)
        box.setText(text)
        files = QCheckBox(tr("Also delete the downloaded files", "Torrents"))
        box.setCheckBox(files)
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)  # Enter must not delete torrents
        if box.exec() != QMessageBox.Yes:
            return
        for ident in ids:
            try:
                engine.remove(ident, delete_files=files.isChecked())
            except T.TorrentError as exc:
                self._warn(str(exc))
        self.refresh()

    # -- settings ----------------------------------------------------------------

    def rss_dialog(self) -> None:
        dlg = RssDialog(lambda: self.rss_check(True), self)
        dlg.exec()
        dlg.deleteLater()

    def rss_check(self, force: bool = False, fetch=None, path=None) -> None:
        """Read the feeds that are due (all of them when ``force``) on a background thread."""
        if self._rss_busy or self._unavailable:
            return
        self._rss_busy = True
        self._rss_path = path

        def work() -> None:
            try:
                feeds = rss.load_feeds(path)
                if force:
                    for feed in feeds:
                        feed["last_checked"] = 0
                ran = [f for f in feeds if rss.due(f)]
                found = rss.check_due(feeds, fetch or rss.fetch_feed)
                if ran:
                    rss.save_state(ran, path)
                self.rss_found.emit(found)
            except Exception:  # noqa: BLE001 - a broken feed must never stop the next check
                self.rss_found.emit([])

        threading.Thread(target=work, daemon=True, name="mdu-rss").start()

    def _on_rss_found(self, results: list) -> None:
        self._rss_busy = False
        for feed, items in results:
            self.add_sources_later(
                [item["link"] for item in items],
                label=feed.get("label", ""),
                folder=feed.get("folder", ""),
                done=lambda outcomes, feed=feed, items=items: self._rss_added(feed, items, outcomes),
            )

    def _rss_added(self, feed: dict, items: list, outcomes: list) -> None:
        """Items that could not be added are forgotten, so the next check tries them again."""
        failed = {o[0] for o in outcomes if o[1] is None}
        if failed:
            try:
                rss.forget_items(feed["id"], [item["id"] for item in items if item["link"] in failed], self._rss_path)
            except Exception:  # noqa: BLE001
                pass
        added = sum(1 for o in outcomes if o[1] is not None)
        if added:
            self.message.emit(tr("RSS {name}: added {n} torrent(s)", "Torrents").format(name=feed["name"], n=added))

    def settings_dialog(self) -> None:
        dlg = TorrentSettingsDialog(self.hub.settings(), self)
        if dlg.exec() == QDialog.Accepted:
            self.hub.update_settings(dlg.values())
            self.message.emit(tr("Torrent settings saved", "Torrents"))
            self.refresh()
        dlg.deleteLater()

    def _toggle_alt(self) -> None:
        settings = self.hub.settings()
        settings["alt_speed_enabled"] = self.buttons["alt"].isChecked()
        self.hub.update_settings(settings)
        self.refresh()

    # -- refreshing ------------------------------------------------------------

    def refresh(self) -> None:
        if self._unavailable:
            return
        if not self.hub.running() and not self.isVisible():
            return  # do not start the engine just because a timer fired on a page nobody opened
        engine = self.engine()
        if engine is None:
            return
        rows = engine.torrents()
        self._row_info = {t["id"]: t for t in rows}
        self.table.setSortingEnabled(False)
        self._rows = {
            item.data(ID_ROLE): r for r in range(self.table.rowCount()) if (item := self.table.item(r, 1)) is not None
        }
        known = set()
        for t in rows:
            known.add(t["id"])
            row = self._row_for(t["id"])
            for col, (_name, key, _w) in enumerate(COLUMNS):
                self._put(row, col, t, key)
        for ident in [i for i in self._rows if i not in known]:
            self._rows.pop(ident)
        # Rows that no longer exist are removed from the bottom so earlier row numbers stay valid.
        for row in reversed(range(self.table.rowCount())):
            item = self.table.item(row, 1)
            if item is None or item.data(ID_ROLE) not in known:
                self.table.removeRow(row)
        self._rows = {self.table.item(r, 1).data(ID_ROLE): r for r in range(self.table.rowCount())}
        self.table.setSortingEnabled(True)
        self._apply_filter()
        self._refresh_status(engine)
        self._update_actions()
        for event in engine.events():
            if event["type"] == "finished":
                done_row = next((t for t in rows if t["id"] == event.get("id")), {})
                self._count_in_statistics(True, done_row)
                self._add_to_history(done_row, event)
                self.torrent_finished.emit(event.get("message") or "")
            elif event["type"] in (
                "error",
                "limit_pause",
                "limit_remove",
                "low_disk",
                "disk_resumed",
                "virus",
                "network",
            ):
                self.message.emit(event["message"])
        self._refresh_detail()
        self._update_empty_state()
        self._deferred &= known
        waiting = [t["id"] for t in rows if t.get("awaiting_files") and t["id"] not in self._deferred]
        if waiting and not self._asking:
            self._asking = True
            QTimer.singleShot(0, lambda ident=waiting[0]: self._ask_which_files(ident))

    def _add_to_history(self, row: dict, event: dict) -> None:
        """A finished torrent gets a History entry, like any other completed download."""
        try:
            name = row.get("name") or event.get("message") or ""
            folder = str(row.get("save_path") or "")
            self.history_entry.emit(
                {
                    "title": name,
                    "website": "BitTorrent",
                    "format": "Torrent",
                    "status": "Completed",
                    "size": bytes_text(int(row.get("size") or 0)),
                    "size_bytes": int(row.get("size") or 0),
                    "folder": folder,
                    "file_path": str(Path(folder) / name) if folder and name else None,
                    "url": str(row.get("magnet") or self._magnet_of(row.get("id"))),
                    "video_id": None,
                }
            )
        except Exception:  # noqa: BLE001 - history must never break the torrent list
            pass

    def _magnet_of(self, ident) -> str:
        try:
            engine = self.engine()
            return engine.magnet_uri(ident) if engine is not None and ident else ""
        except Exception:  # noqa: BLE001 - a missing link is better than a failed history entry
            return ""

    def _retry(self) -> None:
        """Try an errored torrent again: start it and ask its trackers for peers."""
        engine = self.engine()
        if engine is None:
            return
        for ident in self.selected_ids():
            if (self._row_info.get(ident) or {}).get("state") != "Error":
                continue
            try:
                engine.resume(ident)
                engine.reannounce(ident)
            except T.TorrentError as exc:
                self._warn(str(exc))
        self.refresh()

    def _show_in_history(self) -> None:
        ids = self.selected_ids()
        row = self._row_info.get(ids[0]) if ids else None
        if row:
            self.show_in_history.emit(str(row.get("name") or ""))

    def _add_selected_to_history(self) -> None:
        """Backfill: torrents that finished before History tracked them (already-listed ones are skipped by the History page)."""
        for ident in self.selected_ids():
            row = self._row_info.get(ident)
            if row and row.get("is_finished"):
                self._add_to_history(row, {})
        self.message.emit(tr("Added to History.", "Torrents"))

    def _action_flags(self, ids: list[str]) -> dict:
        info = [self._row_info.get(i) for i in ids if self._row_info.get(i)]
        if not info:
            return dict.fromkeys(("resume", "pause", "stopseed", "force", "retry", "finished"), True)
        return {
            "resume": any(t["paused"] for t in info),
            "pause": any(not t["paused"] for t in info),
            "stopseed": any(t["is_finished"] and not t["paused"] for t in info),
            "force": any(t["paused"] or t["state"] == "Queued" for t in info),
            "retry": any(t["state"] == "Error" for t in info),
            "finished": any(t["is_finished"] for t in info),
        }

    def _update_actions(self) -> None:
        if self._unavailable:
            return
        flags = self._action_flags(self.selected_ids())
        has = bool(self.selected_ids())
        for key in ("resume", "pause", "stopseed", "force"):
            on = bool(flags[key]) and has  # act on the selection only
            self.buttons[key].setEnabled(on)
            if key in self.more_actions:
                self.more_actions[key].setEnabled(on)
        self.buttons["remove"].setEnabled(has)

    def _count_in_statistics(self, success: bool, row: dict) -> None:
        """Torrents are part of the download statistics (totals, bytes, time, top sites)."""
        try:
            self.record_stats(
                success,
                int(row.get("size") or 0) if success else 0,
                float(row.get("active_seconds") or 0),
                "BitTorrent",
                "Torrent",
            )
        except Exception:  # noqa: BLE001 - statistics must never break the torrent list
            pass

    def _ask_which_files(self, ident: str) -> None:
        """A magnet link's file list has arrived: let the person pick, then start (or remove) the torrent."""
        try:
            engine = self.engine()
            if engine is None:
                return
            try:
                info = engine.detail(ident, peers=False)
            except T.TorrentError:
                return
            dialog = ChooseFilesDialog(
                info["name"], info["files"], self, skip_patterns=str(self.hub.settings().get("skip_patterns", ""))
            )
            try:
                accepted = dialog.exec() == QDialog.Accepted
                chosen = dialog.priorities() if accepted else None
                remove = dialog.remove_requested
            finally:
                dialog.deleteLater()
            try:
                if accepted:
                    skipped = {i: 0 for i, level in chosen.items() if level == 0}
                    engine.finish_file_choice(ident, skipped or None)
                elif remove:
                    engine.remove(ident, delete_files=False)
                else:
                    self._deferred.add(ident)  # Esc or "Decide later": ask again only from the menu
                    self.message.emit(
                        tr("The torrent waits for you. Use Choose files... in its menu to start it.", "Torrents")
                    )
            except T.TorrentError as exc:
                self._warn(str(exc))
        finally:
            self._asking = False
        self.refresh()

    def _on_filter_chip(self, value) -> None:
        index = self.filter_combo.findData(value)
        if index >= 0 and index != self.filter_combo.currentIndex():
            self.filter_combo.setCurrentIndex(index)

    def _sync_filter_chip(self, _index: int = 0) -> None:
        value = self.filter_combo.currentData() or "All"
        if self.filter_chips.value() != value:
            self.filter_chips.setValue(value)

    def _row_for(self, ident: str) -> int:
        row = self._rows.get(ident)
        if row is not None and row < self.table.rowCount():
            item = self.table.item(row, 1)
            if item is not None and item.data(ID_ROLE) == ident:
                return row
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 1)
            if item is not None and item.data(ID_ROLE) == ident:
                self._rows[ident] = r
                return r
        row = self.table.rowCount()
        self.table.insertRow(row)
        for col in range(len(COLUMNS)):
            self.table.setItem(row, col, _SortItem())
        self.table.item(row, 1).setData(ID_ROLE, ident)
        self._rows[ident] = row
        return row

    def _put(self, row: int, col: int, t: dict, key: str) -> None:
        item = self.table.item(row, col)
        value = t.get(key)
        if key in ("size",):
            text, sort = format_size(value) if value else "", value or 0
        elif key == "progress":
            text, sort = "", float(value)  # the delegate draws the percentage
        elif key in ("down_rate", "up_rate"):
            text, sort = rate_text(value), value
        elif key == "eta":
            text, sort = ("" if value is None or value < 0 else clock_text(value)), value if value >= 0 else 10**12
        elif key == "ratio":
            text, sort = f"{value:.2f}", value
        elif key == "added_on":
            text, sort = when_text(value), value
        elif key == "queue_position":
            text, sort = ("" if value < 0 else str(value + 1)), value
        elif key in ("seeds", "peers"):
            total = t.get(key + "_total", 0)
            text, sort = (f"{value} ({total})" if total else str(value)), value
        else:
            text, sort = str(value if value is not None else ""), str(value if value is not None else "").lower()
        if item.text() != text:
            item.setText(text)
        item.setData(SORT_ROLE, sort)
        if key == "name":
            item.setToolTip(f"{t['name']}\n{t['save_path']}")

    def _apply_filter(self) -> None:
        wanted = self.filter_combo.currentData() or "All"
        needle = self.search_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            state = self.table.item(row, 4).text()
            name = self.table.item(row, 1).text().lower()
            show = (wanted == "All" or state in FILTER_STATES.get(wanted, (wanted,))) and (not needle or needle in name)
            self.table.setRowHidden(row, not show)

    def _refresh_status(self, engine) -> None:
        g = engine.global_status()
        alt = " · " + tr("Alternative speed limits on", "Torrents") if g["alt_speed_active"] else ""
        stopped = sum(1 for t in self._row_info.values() if t.get("state") == "Completed")
        done = f", {stopped} completed" if stopped else ""
        self.status_label.setText(
            f"↓ {rate_text(g['down_rate']) or '0 B/s'}   ↑ {rate_text(g['up_rate']) or '0 B/s'}   ·   "
            f"{g['torrents']} torrents ({g['downloading']} downloading, {g['seeding']} seeding{done})   ·   "
            f"DHT {g['dht_nodes']} nodes   ·   port {g['listen_port']}{alt}"
        )
        self.buttons["alt"].setChecked(bool(g["alt_speed_active"]))

    # -- details ------------------------------------------------------------

    def _selection_changed(self) -> None:
        self._update_actions()
        self._options_loaded_for = ""
        self._refresh_detail(force=True)

    def _refresh_detail(self, force: bool = False) -> None:
        ids = self.selected_ids()
        if len(ids) != 1:
            if not ids:
                for label in self.general.values():
                    label.setText("")
                self.general_body.setVisible(False)
                self.general_hint.setVisible(True)
                for table in (self.trackers_table, self.peers_table):
                    table.setRowCount(0)
                self.files_tree.clear()
            return
        if not force and time.monotonic() - self._last_detail < 2.0:
            return
        self._last_detail = time.monotonic()
        engine = self.engine()
        if engine is None:
            return
        try:
            d = engine.detail(ids[0], peers=self.tabs.currentIndex() == 2)
        except T.TorrentError:
            return
        info = d.get("info", {})
        self.general_hint.setVisible(False)
        self.general_body.setVisible(True)
        put = self._set_general
        put("name", d["name"])
        put("save_path", d["save_path"])
        put("size", bytes_text(d["size"]) if d["size"] else "")
        put("done", f"{bytes_text(d['done'])} ({d['progress']:.1f}%)")
        put("uploaded", bytes_text(d["uploaded"]))
        put("ratio", f"{d['ratio']:.2f}")
        put("availability", f"{d['availability']:.2f}")
        scan_text = {
            "clean": tr("scanned, clean", "Torrents"),
            "infected": tr("scan flagged a file", "Torrents"),
            "running": tr("scanning...", "Torrents"),
            "interrupted": tr("scan interrupted", "Torrents"),
        }.get(d.get("scan_status", ""), "")
        if d.get("waiting_for_disk"):
            scan_text = tr("paused: low disk space", "Torrents")
        put("state", d["state"] + (f" ({scan_text})" if scan_text else ""))
        put(
            "time",
            f"{clock_text(d['active_seconds'])} ({tr('seeding', 'Torrents')} {clock_text(d['seeding_seconds'])})",
        )
        put("added", when_text(d["added_on"]), hide_empty=True)
        put("completed", when_text(d["completed_on"]), hide_empty=True)
        put(
            "pieces",
            f"{d['pieces']['have']} / {d['pieces']['total']}"
            + (f" × {format_size(info['piece_length'])}" if info.get("piece_length") else ""),
        )
        put("hash", info.get("info_hash", d["id"]))
        put("comment", info.get("comment", ""), hide_empty=True)
        put("error", d["error"], hide_empty=True)
        self.general_progress.setValue(int(round(max(0.0, min(100.0, float(d["progress"]))) * 10)))
        self.piece_bar.set_buckets(d["pieces"]["map"])
        self._fill_trackers(d["trackers"])
        self._fill_peers(d["peer_list"])
        if force or self.tabs.currentIndex() == 3 or self.files_tree.topLevelItemCount() == 0:
            self._fill_files(d["files"])  # a long file list is only rebuilt while its tab is showing
        if self._options_loaded_for != d["id"]:  # fill the editors once per selection, not on every tick
            self._options_loaded_for = d["id"]
            self.opt_down.setValue(max(0, d["download_limit"]) // 1024)
            self.opt_up.setValue(max(0, d["upload_limit"]) // 1024)
            self.opt_conn.setValue(max(0, d.get("max_connections", 0)) if d.get("max_connections", 0) > 0 else 0)
            self.opt_ratio.setValue(float(d["ratio_limit"]))
            self.opt_stop_done.setChecked(float(d["ratio_limit"]) == 0.0)
            self.opt_minutes.setValue(int(d["seed_time_limit"]))
            self.opt_label.setText(d["label"])
            self.opt_seq.setChecked(d["sequential"])
            self.opt_super.setChecked(d["super_seeding"])

    def _fill_trackers(self, trackers: list[dict]) -> None:
        t = self.trackers_table
        t.setRowCount(len(trackers))
        for r, row in enumerate(trackers):
            values = (
                row["url"],
                str(row["tier"]),
                row["status"],
                "" if row["seeds"] < 0 else str(row["seeds"]),
                "" if row["peers"] < 0 else str(row["peers"]),
                row["message"],
            )
            for c, text in enumerate(values):
                item = t.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    t.setItem(r, c, item)
                item.setText(text)

    def _fill_peers(self, peers: list[dict]) -> None:
        t = self.peers_table
        t.setRowCount(len(peers))
        for r, p in enumerate(peers):
            values = (
                p["address"],
                p["client"],
                f"{p['progress']:.0f}%",
                rate_text(p["down_rate"]),
                rate_text(p["up_rate"]),
                p["connection"],
                p["flags"],
                p["country"],
            )
            for c, text in enumerate(values):
                item = t.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    t.setItem(r, c, item)
                item.setText(text)

    def _fill_files(self, files: list[dict]) -> None:
        tree = self.files_tree
        selected = {tree.indexOfTopLevelItem(i) for i in tree.selectedItems()}
        if tree.topLevelItemCount() != len(files):
            tree.clear()
            for f in files:
                item = QTreeWidgetItem(["", "", "", ""])
                item.setData(0, Qt.UserRole, f["index"])
                tree.addTopLevelItem(item)
        for i, f in enumerate(files):
            item = tree.topLevelItem(i)
            pct = (f["done"] * 100 // f["size"]) if f["size"] else 100
            for c, text in enumerate(
                (f["path"], format_size(f["size"]), f"{pct}%", tr(f["priority_name"], "Torrents"))
            ):
                item.setText(c, text)
            item.setSelected(i in selected)

    # -- detail actions ------------------------------------------------------------

    def _one(self) -> str | None:
        ids = self.selected_ids()
        if len(ids) != 1:
            self.message.emit(tr("Select one torrent first.", "Torrents"))
            return None
        return ids[0]

    def _apply_priority(self) -> None:
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        indexes = {i.data(0, Qt.UserRole): self.priority_combo.currentData() for i in self.files_tree.selectedItems()}
        if not indexes:
            self.message.emit(tr("Select files first.", "Torrents"))
            return
        try:
            engine.set_file_priorities(ident, indexes)
        except T.TorrentError as exc:
            self._warn(str(exc))
        self._refresh_detail(force=True)

    def _apply_options(self) -> None:
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        try:
            engine.set_limits(
                ident,
                download_kib=self.opt_down.value(),
                upload_kib=self.opt_up.value(),
                max_connections=self.opt_conn.value(),
            )
            engine.set_seeding_rules(
                ident,
                ratio=0.0
                if self.opt_stop_done.isChecked()
                else (
                    self.opt_ratio.value()
                    if self.opt_ratio.value() > 0 or self.opt_ratio.value() == -1
                    else T.USE_GLOBAL
                ),
                minutes=self.opt_minutes.value(),
            )
            engine.set_label(ident, self.opt_label.text())
            engine.set_sequential(ident, self.opt_seq.isChecked())
            engine.set_super_seeding(ident, self.opt_super.isChecked())
            self.message.emit(tr("Torrent options applied", "Torrents"))
        except T.TorrentError as exc:
            self._warn(str(exc))
        self.refresh()

    def _add_trackers(self) -> None:
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        text, ok = QInputDialog.getMultiLineText(
            self, tr("Add trackers", "Torrents"), tr("One tracker address per line:", "Torrents")
        )
        if ok and text.strip():
            try:
                engine.add_trackers(ident, text.splitlines())
            except T.TorrentError as exc:
                self._warn(str(exc))
            self._refresh_detail(force=True)

    def _remove_trackers(self) -> None:
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        urls = [
            self.trackers_table.item(i.row(), 0).text() for i in self.trackers_table.selectionModel().selectedRows()
        ]
        if urls:
            engine.remove_trackers(ident, urls)
            self._refresh_detail(force=True)

    def _add_peer(self) -> None:
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        text, ok = QInputDialog.getText(
            self, tr("Add peer", "Torrents"), tr("Address and port, for example 192.168.1.5:6881", "Torrents")
        )
        if not ok or not text.strip():
            return
        host, _sep, port = text.strip().rpartition(":")
        host = host.strip().strip("[]")
        try:
            engine.add_peer(ident, host, int(port))
        except (T.TorrentError, ValueError) as exc:
            self._warn(str(exc) if isinstance(exc, T.TorrentError) else tr("Type it as address:port.", "Torrents"))

    def _ban_peer(self) -> None:
        engine = self.engine()
        rows = self.peers_table.selectionModel().selectedRows()
        if not rows or engine is None:
            return
        address = self.peers_table.item(rows[0].row(), 0).text().rpartition(":")[0].strip("[]")
        try:
            engine.ban_peer(address)
            self.hub.update_settings(engine.settings)  # keep the ban across restarts
            self.message.emit(tr("Banned {address}", "Torrents").format(address=address))
        except T.TorrentError as exc:
            self._warn(str(exc))

    # -- menu ------------------------------------------------------------

    def _context_menu(self, pos: QPoint) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        engine = self.engine()
        if engine is None:
            return
        menu = QMenu(self)
        flags = self._action_flags(ids)
        entries = [
            ("Resume", lambda: self._each("resume"), flags["resume"]),
            ("Pause", lambda: self._each("pause"), flags["pause"]),
            ("Stop seeding", lambda: self._each("stop-seeding"), flags["stopseed"]),
            ("Force start", lambda: self._each("force-start"), flags["force"]),
            ("Retry", self._retry, flags["retry"]),
            None,
            ("Recheck", lambda: self._each("recheck")),
            ("Announce to trackers", lambda: self._each("reannounce")),
            None,
            ("Choose files...", self._choose_files),
            ("Open folder", self._open_folder),
            ("Show in History", self._show_in_history, flags["finished"]),
            ("Add to History", self._add_selected_to_history, flags["finished"]),
            ("Copy magnet link", self._copy_magnet),
            ("Export .torrent...", self._export),
            ("Set location...", self._move),
            None,
        ]
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            act = QAction(tr(entry[0], "Torrents"), menu)
            act.triggered.connect(entry[1])
            if len(entry) > 2:
                act.setEnabled(entry[2])
            menu.addAction(act)
        queue = menu.addMenu(tr("Queue", "Torrents"))
        for where, text in (
            ("top", "Move to top"),
            ("up", "Move up"),
            ("down", "Move down"),
            ("bottom", "Move to bottom"),
        ):
            act = QAction(tr(text, "Torrents"), queue)
            act.triggered.connect(lambda _=False, w=where: self._each("queue", {"where": w}))
            queue.addAction(act)
        label = QAction(tr("Set label...", "Torrents"), menu)
        label.triggered.connect(self._set_label)
        menu.addAction(label)
        menu.addSeparator()
        remove = QAction(tr("Remove...", "Torrents"), menu)
        remove.triggered.connect(self.remove_selected)
        menu.addAction(remove)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _choose_files(self) -> None:
        """Change which files of the selected torrent are downloaded."""
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        try:
            info = engine.detail(ident, peers=False)
        except T.TorrentError as exc:
            self._warn(str(exc))
            return
        if not info["files"]:
            self._warn(tr("The file list is not known yet (still getting the torrent's information).", "Torrents"))
            return
        wanted = {f["index"] for f in info["files"] if f["priority"] > 0}
        awaiting = bool((self._row_info.get(ident) or {}).get("awaiting_files"))
        dialog = ChooseFilesDialog(info["name"], info["files"], self, chosen=wanted)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            levels = dialog.priorities()
            changes = {i: level for i, level in levels.items() if (level > 0) != (i in wanted)}
        finally:
            dialog.deleteLater()
        try:
            if awaiting:  # a magnet that was waiting for this choice: start it now
                self._deferred.discard(ident)
                engine.finish_file_choice(ident, {i: 0 for i, level in levels.items() if level == 0} or None)
            elif changes:
                engine.set_file_priorities(ident, changes)
        except T.TorrentError as exc:
            self._warn(str(exc))

    def _open_folder(self) -> None:
        engine = self.engine()
        if engine is None:
            return
        for ident in self.selected_ids()[:1]:
            row = next((t for t in engine.torrents() if t["id"] == ident), None)
            if row:
                open_folder(row["save_path"])

    def _copy_magnet(self) -> None:
        engine = self.engine()
        if engine is None:
            return
        try:
            links = [engine.magnet_uri(i) for i in self.selected_ids()]
        except T.TorrentError as exc:
            self._warn(str(exc))
            return
        if links:
            QGuiApplication.clipboard().setText("\n".join(links))
            self.message.emit(tr("Magnet link copied", "Torrents"))

    def _export(self) -> None:
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Export .torrent", "Torrents"), "", "Torrent files (*.torrent)")
        if path:
            try:
                engine.export_torrent(ident, path)
                self.message.emit(tr("Saved {file}", "Torrents").format(file=path))
            except (T.TorrentError, OSError) as exc:
                self._warn(str(exc))

    def _move(self) -> None:
        engine = self.engine()
        ids = self.selected_ids()
        if not ids or engine is None:
            return
        path = QFileDialog.getExistingDirectory(self, tr("Move the data to", "Torrents"))
        if path:
            self._each("move", {"path": path})

    def _set_label(self) -> None:
        text, ok = QInputDialog.getText(
            self, tr("Label", "Torrents"), tr("Label for the selected torrents:", "Torrents")
        )
        if ok:
            self._each("label", {"label": text})

    def shutdown(self) -> None:
        """Stop refreshing and save every torrent's progress (called when the app closes)."""
        self._closing = True  # a feed check that ends now must not start the engine again
        self.timer.stop()
        self.rss_timer.stop()
        self.hub.shutdown()
