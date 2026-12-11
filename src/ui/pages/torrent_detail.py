"""The detail pane of the torrents page: general, trackers, peers, files and options, and the actions on them."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import tr
from core.downloads import torrent as T
from core.utils import format_size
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


class TorrentDetailMixin:
    """Methods of `TorrentsPage` that build and fill the detail pane (the page supplies the widgets and engine)."""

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
