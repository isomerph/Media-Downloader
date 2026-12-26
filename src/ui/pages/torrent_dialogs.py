"""Torrent settings, add, choose-files, feed, RSS and create dialogs (split out of torrents.py)."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import tr
from core.downloads import torrent as T
from core.formatting import format_timestamp_localized
from core.net import rss
from core.system import suppressed
from core.utils import format_size

# ---------------------------------------------------------------------------
# Settings dialog. Labels, tabs and units for every key in core.downloads.torrent.SETTINGS_TABLE.
# (tab, label, tooltip, suffix). A key missing here would not appear: a test keeps both tables in step.
# ---------------------------------------------------------------------------

SETTING_UI: dict[str, tuple] = {
    "save_path": (
        "Downloads",
        "Default save folder",
        "Where new torrents are saved unless you pick another folder.",
        "",
    ),
    "incomplete_path": (
        "Downloads",
        "Keep incomplete torrents in",
        "Files are kept here while a torrent downloads, then moved to the save folder. Empty: download straight into the save folder.",
        "",
    ),
    "add_paused": ("Downloads", "Add new torrents paused", "", ""),
    "preallocate": (
        "Downloads",
        "Allocate full file sizes up front",
        "Reserves the disk space at the start instead of growing files as data arrives.",
        "",
    ),
    "append_part_suffix": ("Downloads", "Add a suffix to unfinished files", "Not applied by this engine.", ""),
    "sequential_by_default": (
        "Downloads",
        "Download in order by default",
        "Gets pieces from the start of the file first. Good for watching while it downloads; slower for the swarm.",
        "",
    ),
    "super_seeding_by_default": (
        "Downloads",
        "Super-seed new torrents when seeding",
        "Helps a first seeder share a rare torrent efficiently. Do not use it on torrents that already have many seeds.",
        "",
    ),
    "extra_trackers_enabled": ("Downloads", "Add these trackers to every new torrent", "", ""),
    "extra_trackers": ("Downloads", "Extra trackers (one per line)", "", ""),
    "skip_patterns": (
        "Downloads",
        "Never download files named (one pattern per line)",
        "For example *.exe or *russian*. A torrent is never left with no files.",
        "",
    ),
    "tracker_labels": (
        "Downloads",
        "Label by tracker (part of tracker address = label, one per line)",
        "For example tracker.example.org = Movies. New torrents from that tracker get the label (and its save folder) unless you pick one.",
        "",
    ),
    "label_folders": (
        "Downloads",
        "Save folder for a label (label = folder, one per line)",
        "For example Games = D:/Games. Used when a torrent is added with that label and the folder was not changed.",
        "",
    ),
    "listen_port": (
        "Connection",
        "Port for incoming connections",
        "0 picks a random port. Forward this port on your router for the best speeds.",
        "",
    ),
    "network_interface": (
        "Connection",
        "Network interface (name or address)",
        "Bind to one adapter, for example a VPN. Empty uses all of them. Nothing is sent if the adapter is down.",
        "",
    ),
    "use_ipv6": ("Connection", "Also listen on IPv6", "", ""),
    "upnp": ("Connection", "Open the port with UPnP", "", ""),
    "natpmp": ("Connection", "Open the port with NAT-PMP", "", ""),
    "max_connections": ("Connection", "Connections, all torrents", "0 means no limit.", ""),
    "max_connections_per_torrent": ("Connection", "Connections per torrent", "0 means no limit.", ""),
    "max_uploads": (
        "Connection",
        "Upload slots, all torrents",
        "How many peers you upload to at once. 0 means no limit.",
        "",
    ),
    "max_uploads_per_torrent": ("Connection", "Upload slots per torrent", "0 means no limit.", ""),
    "outgoing_port_start": ("Connection", "Outgoing ports from", "0 lets the system choose.", ""),
    "outgoing_port_end": ("Connection", "Outgoing ports to", "", ""),
    "proxy_type": ("Connection", "Proxy type", "", ""),
    "proxy_host": ("Connection", "Proxy host", "", ""),
    "proxy_port": ("Connection", "Proxy port", "", ""),
    "proxy_username": ("Connection", "Proxy user name", "", ""),
    "proxy_password": ("Connection", "Proxy password", "", ""),
    "proxy_peers": ("Connection", "Use the proxy for peer connections", "", ""),
    "proxy_trackers": ("Connection", "Use the proxy for trackers", "", ""),
    "proxy_hostnames": ("Connection", "Let the proxy look up host names", "", ""),
    "proxy_only_for_torrents": (
        "Connection",
        "Proxy only for torrents",
        "The engine's proxy always applies to torrent traffic only.",
        "",
    ),
    "announce_ip": (
        "Connection",
        "Address to tell trackers",
        "Only if the address trackers see is wrong (for example behind some VPNs). Empty is normal.",
        "",
    ),
    "download_limit": ("Speed", "Download limit", "0 means no limit.", " KiB/s"),
    "upload_limit": (
        "Speed",
        "Upload limit",
        "0 means no limit. A limit a little under your line's upload speed keeps downloads fast.",
        " KiB/s",
    ),
    "alt_download_limit": ("Speed", "Alternative download limit", "", " KiB/s"),
    "alt_upload_limit": ("Speed", "Alternative upload limit", "", " KiB/s"),
    "alt_speed_enabled": ("Speed", "Use the alternative limits now", "", ""),
    "alt_speed_schedule": ("Speed", "Use the alternative limits on a schedule", "", ""),
    "alt_speed_days": ("Speed", "Schedule days", "daily, weekdays, weekend, or a list such as mon,wed,fri", ""),
    "alt_speed_start": ("Speed", "Schedule from (HH:MM)", "", ""),
    "alt_speed_end": (
        "Speed",
        "Schedule until (HH:MM)",
        "A window that ends after midnight belongs to the day it starts.",
        "",
    ),
    "limit_utp": ("Speed", "Apply limits to uTP connections", "", ""),
    "limit_overhead": ("Speed", "Count protocol overhead in the limits", "", ""),
    "limit_lan_peers": (
        "Speed",
        "Apply limits to peers on your local network",
        "Off means local peers are not limited.",
        "",
    ),
    "dht": (
        "BitTorrent",
        "Find peers with DHT",
        "Turn off for private torrents only if you never use public ones.",
        "",
    ),
    "pex": ("BitTorrent", "Exchange peers with other peers (PEX)", "Always off for private torrents.", ""),
    "lsd": ("BitTorrent", "Find peers on the local network", "", ""),
    "encryption": (
        "BitTorrent",
        "Encryption",
        "prefer: use it when the other side can; require: refuse plain connections; disable: never.",
        "",
    ),
    "anonymous_mode": (
        "BitTorrent",
        "Anonymous mode",
        "Hides the client name and version and stops port mapping and local discovery. Use with a proxy.",
        "",
    ),
    "enable_tcp": ("BitTorrent", "Allow TCP connections", "", ""),
    "enable_utp": ("BitTorrent", "Allow uTP connections", "", ""),
    "utp_tcp_mixed": ("BitTorrent", "When mixing uTP and TCP", "", ""),
    "max_active_downloads": ("BitTorrent", "Active downloads at once", "0 means no limit.", ""),
    "max_active_seeds": ("BitTorrent", "Active seeds at once", "0 means no limit.", ""),
    "max_active_total": ("BitTorrent", "Active torrents at once", "0 means no limit.", ""),
    "max_active_checking": ("BitTorrent", "Torrents being checked at once", "", ""),
    "skip_slow_torrents": ("BitTorrent", "Slow torrents do not count towards these limits", "", ""),
    "slow_download_rate": ("BitTorrent", "A download slower than this is slow", "", " KiB/s"),
    "slow_upload_rate": ("BitTorrent", "An upload slower than this is slow", "", " KiB/s"),
    "min_free_space_mb": (
        "BitTorrent",
        "Keep this much disk free (MB)",
        "Torrents pause when the drive falls below this, and a .torrent that cannot fit is refused. 0 turns it off.",
        " MB",
    ),
    "stop_when_complete": (
        "BitTorrent",
        "Stop as soon as a download finishes",
        "No seeding afterwards. Torrents that only seed (ones you created) are not affected. A torrent can override this in its Options tab.",
        "",
    ),
    "ratio_limit_enabled": ("BitTorrent", "Stop seeding at a share ratio", "", ""),
    "ratio_limit": (
        "BitTorrent",
        "Share ratio",
        "Uploaded divided by downloaded (by the torrent's size when nothing was downloaded).",
        "",
    ),
    "seed_time_limit_enabled": ("BitTorrent", "Stop seeding after a time", "", ""),
    "seed_time_limit": ("BitTorrent", "Seeding time", "", " min"),
    "limit_action": ("BitTorrent", "When a seeding limit is reached", "", ""),
    "announce_to_all_trackers": ("BitTorrent", "Announce to all trackers in a tier", "", ""),
    "announce_to_all_tiers": ("BitTorrent", "Announce to all tiers", "", ""),
    "disk_threads": ("Advanced", "Disk threads", "", ""),
    "hashing_threads": ("Advanced", "Hashing threads", "Used when checking files.", ""),
    "file_pool_size": ("Advanced", "Open files kept at once", "", ""),
    "disk_queue_mb": (
        "Advanced",
        "Write queue",
        "Data waiting to be written to disk before downloads slow down.",
        " MiB",
    ),
    "recheck_memory_mb": ("Advanced", "Memory for checking files", "", " MiB"),
    "send_buffer_kib": ("Advanced", "Send buffer", "", " KiB"),
    "peer_turnover_percent": (
        "Advanced",
        "Peers replaced per round",
        "Share of peers swapped out to find faster ones.",
        " %",
    ),
    "request_timeout": ("Advanced", "Piece request timeout", "", " s"),
    "peer_timeout": ("Advanced", "Peer timeout", "", " s"),
    "tracker_timeout": ("Advanced", "Tracker timeout", "", " s"),
    "max_peer_list": ("Advanced", "Known peers per torrent", "", ""),
    "allow_multiple_per_ip": ("Advanced", "Allow several connections from one address", "", ""),
    "strict_super_seeding": ("Advanced", "Strict super seeding", "Not applied by this engine.", ""),
    "validate_https_trackers": ("Advanced", "Check HTTPS tracker certificates", "", ""),
    "ssrf_mitigation": ("Advanced", "Refuse trackers that point at your own network", "", ""),
    "peer_dscp": ("Advanced", "Traffic class (DSCP) for peer traffic", "", ""),
    "user_agent": ("Advanced", "Client name sent to trackers", "Empty uses the default.", ""),
    "ip_filter_path": (
        "Advanced",
        "Block list file",
        "A file of address ranges to refuse (eMule .dat, PeerGuardian or plain ranges).",
        "",
    ),
    "banned_ips": (
        "Advanced",
        "Banned addresses (one per line)",
        "Addresses or ranges such as 1.2.3.4-1.2.3.9 or 10.0.0.0/24.",
        "",
    ),
    "resume_save_seconds": ("Advanced", "Save progress every", "Progress is also saved when you close the app.", " s"),
}
TAB_ORDER = ("Downloads", "Connection", "Speed", "BitTorrent", "Advanced")
PATH_KEYS = {"save_path", "incomplete_path", "ip_filter_path"}
MULTILINE_KEYS = {"extra_trackers", "banned_ips", "skip_patterns", "label_folders", "tracker_labels"}
ZERO_MEANS_OFF = {
    "max_connections",
    "max_connections_per_torrent",
    "max_uploads",
    "max_uploads_per_torrent",
    "download_limit",
    "upload_limit",
    "alt_download_limit",
    "alt_upload_limit",
    "max_active_downloads",
    "max_active_seeds",
    "max_active_total",
    "outgoing_port_start",
    "outgoing_port_end",
}


class TorrentSettingsDialog(QDialog):
    """Every torrent setting in tabs. ``values()`` returns a settings dict; the caller applies and saves it."""

    def __init__(self, settings: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Torrent settings", "Torrents"))
        # Never taller than the usable screen (the taskbar is excluded), so the OK / Restore buttons stay reachable;
        # each tab scrolls instead.
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        room = screen.availableGeometry() if screen is not None else None
        self.resize(min(720, room.width() - 40) if room else 720, min(640, room.height() - 80) if room else 640)
        self._widgets: dict[str, QWidget] = {}
        self._initial = T.normalize_settings(settings)
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        forms: dict[str, QFormLayout] = {}
        for name in TAB_ORDER:
            page = QWidget()
            form = QFormLayout(page)
            form.setLabelAlignment(Qt.AlignRight)
            forms[name] = form
            scroller = QScrollArea()
            scroller.setWidgetResizable(True)
            scroller.setFrameShape(QFrame.NoFrame)
            scroller.setWidget(page)
            self.tabs.addTab(scroller, tr(name, "Torrents"))
        for key, _default, kind, low, high in T.SETTINGS_TABLE:
            tab, label, tip, suffix = SETTING_UI[key]
            widget = self._make(key, kind, low, high, suffix)
            widget.setToolTip(tr(tip, "Torrents") if tip else "")
            widget.setAccessibleName(tr(label, "Torrents"))
            self._widgets[key] = widget
            self._set(key, self._initial[key])
            caption = QLabel(tr(label, "Torrents"))
            caption.setBuddy(widget)
            caption.setToolTip(widget.toolTip())
            forms[tab].addRow(caption, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self._restore_defaults)
        outer.addWidget(buttons)

    def _make(self, key: str, kind: str, low, high, suffix: str) -> QWidget:
        if kind == "bool":
            return QCheckBox()
        if kind == "int":
            box = QSpinBox()
            box.setRange(int(low), int(high))
            if suffix:
                box.setSuffix(suffix)
            if key in ZERO_MEANS_OFF:
                box.setSpecialValueText(tr("Unlimited" if "limit" in key or "max" in key else "Automatic", "Torrents"))
            return box
        if kind == "float":
            box = QDoubleSpinBox()
            box.setRange(float(low), float(high))
            box.setDecimals(2)
            return box
        if kind == "choice":
            combo = QComboBox()
            for choice in high:
                combo.addItem(choice.replace("_", " "), choice)
            return combo
        if key in MULTILINE_KEYS:
            edit = QPlainTextEdit()
            edit.setFixedHeight(90)
            return edit
        if key in PATH_KEYS:
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            line = QLineEdit()
            browse = QPushButton(tr("Browse...", "Torrents"))
            browse.clicked.connect(lambda _=False, k=key, ln=line: self._browse(k, ln))
            row.addWidget(line, 1)
            row.addWidget(browse)
            holder.line = line  # type: ignore[attr-defined]
            return holder
        line = QLineEdit()
        if key == "proxy_password":
            line.setEchoMode(QLineEdit.Password)
        return line

    def _browse(self, key: str, line: QLineEdit) -> None:
        if key == "ip_filter_path":
            path, _ = QFileDialog.getOpenFileName(self, tr("Block list file", "Torrents"), line.text())
        else:
            path = QFileDialog.getExistingDirectory(self, tr("Choose a folder", "Torrents"), line.text())
        if path:
            line.setText(path)

    def _set(self, key: str, value) -> None:
        widget = self._widgets[key]
        if isinstance(widget, QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QSpinBox):
            widget.setValue(int(value))
        elif isinstance(widget, QDoubleSpinBox):
            widget.setValue(float(value))
        elif isinstance(widget, QComboBox):
            widget.setCurrentIndex(max(0, widget.findData(value)))
        elif isinstance(widget, QPlainTextEdit):
            widget.setPlainText(str(value))
        elif hasattr(widget, "line"):
            widget.line.setText(str(value))
        else:
            widget.setText(str(value))

    def _get(self, key: str):
        widget = self._widgets[key]
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            return widget.value()
        if isinstance(widget, QComboBox):
            return widget.currentData()
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText().strip()
        if hasattr(widget, "line"):
            return widget.line.text().strip()
        return widget.text().strip()

    def _restore_defaults(self) -> None:
        for key, value in T.DEFAULTS.items():
            if key != "save_path":  # the save folder is a choice, not a default
                self._set(key, value)

    def values(self) -> dict:
        return T.normalize_settings({key: self._get(key) for key in self._widgets})


# ---------------------------------------------------------------------------
# Add and create dialogs
# ---------------------------------------------------------------------------


class AddTorrentDialog(QDialog):
    """Magnet links, links to .torrent files and local .torrent files; for one .torrent file, choose its files."""

    def __init__(
        self,
        default_folder: str,
        parent: QWidget | None = None,
        sources: list[str] | None = None,
        label_folders: str = "",
    ):
        super().__init__(parent)
        self._default_folder, self._label_folders = default_folder, label_folders
        self.setWindowTitle(tr("Add torrents", "Torrents"))
        self.resize(640, 520)
        outer = QVBoxLayout(self)
        outer.addWidget(QLabel(tr("Paste magnet links or links to .torrent files, one per line.", "Torrents")))
        self.sources_edit = QPlainTextEdit()
        self.sources_edit.setPlaceholderText("magnet:?xt=urn:btih:...")
        self.sources_edit.setAccessibleName(tr("Magnet links and torrent addresses", "Torrents"))
        self.sources_edit.setFixedHeight(110)
        if sources:
            self.sources_edit.setPlainText("\n".join(sources))
        outer.addWidget(self.sources_edit)
        files_row = QHBoxLayout()
        self.files_btn = QPushButton(tr("Add .torrent files...", "Torrents"))
        self.files_btn.clicked.connect(self._pick_files)
        files_row.addWidget(self.files_btn)
        files_row.addStretch(1)
        outer.addLayout(files_row)
        form = QFormLayout()
        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit(default_folder)
        self.folder_edit.setAccessibleName(tr("Save folder", "Torrents"))
        browse = QPushButton(tr("Browse...", "Torrents"))
        browse.clicked.connect(self._pick_folder)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        form.addRow(tr("Save in", "Torrents"), folder_row)
        self.label_edit = QLineEdit()
        self.label_edit.setAccessibleName(tr("Label", "Torrents"))
        form.addRow(tr("Label", "Torrents"), self.label_edit)
        outer.addLayout(form)
        flags = QHBoxLayout()
        self.paused_check = QCheckBox(tr("Add paused", "Torrents"))
        self.sequential_check = QCheckBox(tr("Download in order", "Torrents"))
        self.force_check = QCheckBox(tr("Start now (ignore queue limits)", "Torrents"))
        for box in (self.paused_check, self.sequential_check, self.force_check):
            flags.addWidget(box)
        outer.addLayout(flags)
        self.choose_check = QCheckBox(
            tr("Choose which files to download once a magnet link's details arrive", "Torrents")
        )
        self.choose_check.setChecked(True)
        outer.addWidget(self.choose_check)
        self._boxes = {
            "paused": self.paused_check,
            "sequential": self.sequential_check,
            "force": self.force_check,
            "choose": self.choose_check,
        }
        self._restore_choices()
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("File", "Torrents"), tr("Size", "Torrents")])
        self.tree.setAccessibleName(tr("Files in the torrent", "Torrents"))
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setVisible(False)
        outer.addWidget(self.tree, 1)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        outer.addWidget(self.note)
        self._refresh_timer = QTimer(self)  # not on every keystroke: a path may point at a slow place
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(400)
        self._refresh_timer.timeout.connect(self._refresh_files)
        self.sources_edit.textChanged.connect(lambda: self._refresh_timer.start())
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self._refresh_files()

    @staticmethod
    def _store():
        from PySide6.QtCore import QSettings

        return QSettings("MediaDownloaderUltra", "AddTorrentDialog")

    def _restore_choices(self) -> None:
        try:
            store = self._store()
            for key, box in self._boxes.items():
                value = store.value(key)
                if value is not None:
                    box.setChecked(str(value).lower() in ("true", "1"))
        except Exception:  # noqa: BLE001 - remembering the choices is a convenience only
            suppressed.note()

    def accept(self) -> None:
        try:
            store = self._store()
            for key, box in self._boxes.items():
                store.setValue(key, box.isChecked())
        except Exception:  # noqa: BLE001
            suppressed.note()
        super().accept()

    def _pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Choose .torrent files", "Torrents"), "", "Torrent files (*.torrent)"
        )
        if paths:
            existing = self.sources_edit.toPlainText().strip()
            self.sources_edit.setPlainText((existing + "\n" if existing else "") + "\n".join(paths))

    def _pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, tr("Choose a folder", "Torrents"), self.folder_edit.text())
        if path:
            self.folder_edit.setText(path)

    def sources(self) -> list[str]:
        seen, out = set(), []
        for line in self.sources_edit.toPlainText().splitlines():
            line = line.strip().strip('"')
            if line and line not in seen:
                seen.add(line)
                out.append(line)
        return out

    def _refresh_files(self) -> None:
        """With exactly one local .torrent file, list its files so some can be left out."""
        self.tree.clear()
        self.tree.setVisible(False)
        self.note.setText("")
        sources = self.sources()
        if (
            len(sources) != 1
            or T.is_magnet(sources[0])
            or "://" in sources[0]
            or sources[0].startswith(("\\\\", "//"))
            or not Path(sources[0]).is_file()
        ):
            return  # also never touch a network share just because it was typed
        try:
            info = T.read_torrent_files(sources[0])
        except T.TorrentError as exc:
            self.note.setText(str(exc))
            return
        self.tree.setVisible(True)
        for index, entry in enumerate(info["files"]):
            item = QTreeWidgetItem([entry["path"], format_size(entry["size"])])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(0, Qt.Checked)
            item.setData(0, Qt.UserRole, index)
            self.tree.addTopLevelItem(item)
        self.note.setText(
            f"{info['name']}: {len(info['files'])} files, {format_size(info['total'])}"
            + (" (private torrent)" if info["private"] else "")
        )

    def file_priorities(self) -> list[int] | None:
        """One value per visible file (0 = skip), or None when every file is wanted or the list is not shown."""
        if self.tree.isHidden() or self.tree.topLevelItemCount() == 0:
            return None
        values = [
            4 if self.tree.topLevelItem(i).checkState(0) == Qt.Checked else 0
            for i in range(self.tree.topLevelItemCount())
        ]
        return None if all(values) else values

    def options(self) -> dict:
        folder = self.folder_edit.text().strip()
        mapped = T.label_folder(self._label_folders, self.label_edit.text())
        if mapped and folder == self._default_folder:
            folder = mapped  # a label with its own folder, and the folder was left alone
        return {
            "folder": folder,
            "label": self.label_edit.text().strip(),
            "paused": self.paused_check.isChecked() or None,
            "sequential": self.sequential_check.isChecked() or None,
            "force_start": self.force_check.isChecked(),
            "file_priorities": self.file_priorities(),
            "choose_files": self.choose_check.isChecked(),
        }


class ChooseFilesDialog(QDialog):
    """Shown for a magnet link once its file list has arrived: tick the files (or whole folders) to download."""

    def __init__(
        self,
        name: str,
        files: list[dict],
        parent: QWidget | None = None,
        chosen: set | None = None,
        skip_patterns: str = "",
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Choose files", "Torrents"))
        self.resize(640, 560)
        self._files = files
        self.remove_requested = False
        self._bulk = False
        self._sizes = {int(f["index"]): int(f["size"]) for f in files}
        self._checked: dict[int, bool] = {}
        self._count = 0
        self._bytes = 0
        outer = QVBoxLayout(self)
        title = QLabel(name)
        title.setProperty("role", "title")
        title.setWordWrap(True)
        outer.addWidget(title)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(tr("Filter files, for example english", "Torrents"))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setAccessibleName(tr("Filter files", "Torrents"))
        self.filter_edit.textChanged.connect(self._apply_filter)
        outer.addWidget(self.filter_edit)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("File", "Torrents"), tr("Size", "Torrents")])
        self.tree.setAccessibleName(tr("Files in the torrent", "Torrents"))
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        outer.addWidget(self.tree, 1)
        self._leaves: dict[int, QTreeWidgetItem] = {}
        folders: dict[tuple, QTreeWidgetItem] = {}
        totals: dict[tuple, int] = {}
        for entry in files:
            parts = [p for p in str(entry["path"]).replace("\\", "/").split("/") if p]
            for depth in range(len(parts) - 1):
                key = tuple(parts[: depth + 1])
                totals[key] = totals.get(key, 0) + int(entry["size"])
            parent = self.tree.invisibleRootItem()
            for depth, part in enumerate(parts[:-1]):
                key = tuple(parts[: depth + 1])
                if key not in folders:
                    folder = QTreeWidgetItem(parent, [part, ""])
                    folder.setFlags(folder.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
                    folder.setCheckState(0, Qt.Checked)
                    folders[key] = folder
                parent = folders[key]
            leaf = QTreeWidgetItem(parent, [parts[-1] if parts else str(entry["path"]), format_size(entry["size"])])
            leaf.setFlags(leaf.flags() | Qt.ItemIsUserCheckable)
            wanted = chosen is None or int(entry["index"]) in chosen
            if chosen is None and skip_patterns and T.skip_matches(skip_patterns, entry["path"]):
                wanted = False
            leaf.setCheckState(0, Qt.Checked if wanted else Qt.Unchecked)
            leaf.setData(0, Qt.UserRole, int(entry["index"]))
            self._leaves[int(entry["index"])] = leaf
        for key, folder in folders.items():
            folder.setText(1, format_size(totals.get(key, 0)))
        self.tree.expandAll()
        row = QHBoxLayout()
        all_btn, none_btn = QPushButton(tr("Select all", "Torrents")), QPushButton(tr("Select none", "Torrents"))
        all_btn.clicked.connect(lambda: self.set_all(True))
        none_btn.clicked.connect(lambda: self.set_all(False))
        self.total_label = QLabel("")
        row.addWidget(all_btn)
        row.addWidget(none_btn)
        row.addStretch(1)
        row.addWidget(self.total_label)
        outer.addLayout(row)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText(tr("Download", "Torrents"))
        if chosen is None:  # a magnet link: Esc or the X only postpones; removing is its own button
            self.buttons.button(QDialogButtonBox.Cancel).setText(tr("Decide later", "Torrents"))
            remove_btn = self.buttons.addButton(tr("Remove torrent", "Torrents"), QDialogButtonBox.DestructiveRole)
            remove_btn.clicked.connect(self._remove)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.tree.itemChanged.connect(self._item_changed)
        self._update_total()

    def _remove(self) -> None:
        self.remove_requested = True
        self.reject()

    def set_all(self, on: bool) -> None:
        """Tick or untick every file that is showing (so a filter narrows what Select all means)."""
        self._bulk = True
        try:
            for leaf in self._leaves.values():
                if not leaf.isHidden():
                    leaf.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
        finally:
            self._bulk = False
        self._update_total()

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for leaf in self._leaves.values():
            leaf.setHidden(bool(needle) and needle not in leaf.text(0).lower() and needle not in self._path_of(leaf))

        def sweep(item) -> bool:
            if item.childCount() == 0:
                return not item.isHidden()
            shown = False
            for i in range(item.childCount()):
                shown = sweep(item.child(i)) or shown
            item.setHidden(not shown)
            return shown

        for i in range(self.tree.topLevelItemCount()):
            sweep(self.tree.topLevelItem(i))

    @staticmethod
    def _path_of(leaf) -> str:
        parts, item = [], leaf
        while item is not None:
            parts.append(item.text(0))
            item = item.parent()
        return "/".join(reversed(parts)).lower()

    def _update_total(self) -> None:
        self._checked = {i: leaf.checkState(0) == Qt.Checked for i, leaf in self._leaves.items()}
        self._count = sum(1 for on in self._checked.values() if on)
        self._bytes = sum(self._sizes.get(i, 0) for i, on in self._checked.items() if on)
        self._show_total()

    def _show_total(self) -> None:
        self.total_label.setText(
            tr("{n} of {total} files, {size}", "Torrents").format(
                n=self._count, total=len(self._leaves), size=format_size(self._bytes)
            )
        )
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(self._count > 0)

    def _item_changed(self, item, _column: int = 0) -> None:
        """A file was ticked or unticked: adjust the totals by that one file (a folder tick changes many)."""
        if self._bulk or item.childCount():
            return
        index = item.data(0, Qt.UserRole)
        if index not in self._leaves:
            return
        now = item.checkState(0) == Qt.Checked
        if self._checked.get(index) == now:
            return
        self._checked[index] = now
        self._count += 1 if now else -1
        self._bytes += self._sizes.get(index, 0) * (1 if now else -1)
        self._show_total()

    def priorities(self) -> dict[int, int]:
        """Every file: 4 (normal) when ticked, 0 (skip) when not."""
        return {i: (4 if leaf.checkState(0) == Qt.Checked else 0) for i, leaf in self._leaves.items()}


class FeedEditDialog(QDialog):
    """One RSS feed: where it is, what to add from it, and where the torrents go."""

    def __init__(self, feed: dict | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("RSS feed", "Torrents"))
        self.resize(520, 480)
        feed = feed or {}
        self._feed = feed
        form = QFormLayout(self)
        self.name_edit = QLineEdit(str(feed.get("name", "")))
        self.url_edit = QLineEdit(str(feed.get("url", "")))
        self.include_edit = QPlainTextEdit(str(feed.get("include", "")))
        self.exclude_edit = QPlainTextEdit(str(feed.get("exclude", "")))
        for edit in (self.include_edit, self.exclude_edit):
            edit.setFixedHeight(70)
        self.label_edit = QLineEdit(str(feed.get("label", "")))
        self.folder_edit = QLineEdit(str(feed.get("folder", "")))
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(rss.MIN_INTERVAL, 10080)
        self.interval_spin.setSuffix(tr(" minutes", "Torrents"))
        self.interval_spin.setValue(int(feed.get("interval_min", 30)))
        self.kind_combo = QComboBox()
        self.kind_combo.addItem(tr("Torrents (magnet or .torrent links)", "Torrents"), "torrent")
        self.kind_combo.addItem(tr("Videos and audio (pages for the download queue)", "Torrents"), "media")
        self.kind_combo.setCurrentIndex(1 if feed.get("kind") == "media" else 0)
        self.enabled_check = QCheckBox(tr("Check this feed", "Torrents"))
        self.enabled_check.setChecked(feed.get("enabled", True) is not False)
        self.existing_check = QCheckBox(tr("Also add the items already in the feed", "Torrents"))
        self.existing_check.setChecked(bool(feed.get("add_existing")))
        for widget, name in (
            (self.name_edit, "Name"),
            (self.url_edit, "Feed address"),
            (self.kind_combo, "Feed contains"),
            (self.include_edit, "Add items that match"),
            (self.exclude_edit, "Skip items that match"),
            (self.label_edit, "Label"),
            (self.folder_edit, "Save folder"),
            (self.interval_spin, "Check every"),
        ):
            widget.setAccessibleName(tr(name, "Torrents"))
            form.addRow(tr(name, "Torrents"), widget)
        hint = QLabel(
            tr(
                "One pattern per line. A word matches anywhere in the title; use * for a whole-title pattern. "
                "Leave 'Add items that match' empty to add everything.",
                "Torrents",
            )
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "caption")
        form.addRow(hint)
        form.addRow(self.enabled_check)
        form.addRow(self.existing_check)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        form.addRow(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _accept(self) -> None:
        if rss.clean_feed(self.values()) is None:
            self.note.setText(tr("The feed address must start with http:// or https://", "Torrents"))
            return
        self.accept()

    def values(self) -> dict:
        return {
            **self._feed,
            "name": self.name_edit.text().strip(),
            "url": self.url_edit.text().strip(),
            "include": self.include_edit.toPlainText().strip(),
            "exclude": self.exclude_edit.toPlainText().strip(),
            "label": self.label_edit.text().strip(),
            "folder": self.folder_edit.text().strip(),
            "interval_min": self.interval_spin.value(),
            "kind": self.kind_combo.currentData(),
            "enabled": self.enabled_check.isChecked(),
            "add_existing": self.existing_check.isChecked(),
        }


class RssFeedsPanel(QWidget):
    """The list of feeds. Changes are saved as they are made; ``check_now`` runs a check straight away.

    Used by the Feeds page and, wrapped in ``RssDialog``, by the Torrents toolbar."""

    checked = Signal()  # "Check now" was pressed

    def __init__(self, check_now=None, parent: QWidget | None = None, path=None):
        super().__init__(parent)
        self._path, self._check_now = path, check_now
        self._feeds = rss.load_feeds(path)
        outer = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([tr(h, "Torrents") for h in ("Name", "Address", "On", "Last check")])
        self.table.setAccessibleName(tr("RSS feeds", "Torrents"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 150)
        self.table.setColumnWidth(1, 250)
        self.table.setColumnWidth(2, 40)
        self.table.doubleClicked.connect(lambda _i: self.edit_feed())
        outer.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, slot in (
            ("Add...", self.add_feed),
            ("Edit...", self.edit_feed),
            ("Remove", self.remove_feed),
            ("Check now", self.check_now),
        ):
            btn = QPushButton(tr(text, "Torrents"))
            btn.clicked.connect(slot)
            row.addWidget(btn)
        row.addStretch(1)
        outer.addLayout(row)
        self._fill()

    def reload(self) -> None:
        """Re-read the saved feeds (a background check updates "Last check")."""
        self._feeds = rss.load_feeds(self._path)
        self._fill()

    def _fill(self) -> None:
        self.table.setRowCount(len(self._feeds))
        for r, feed in enumerate(self._feeds):
            when = (
                format_timestamp_localized(feed["last_checked"], with_time=True)
                if feed["last_checked"]
                else tr("never", "Torrents")
            )
            if feed["last_error"]:
                when += "  " + feed["last_error"]
            for c, text in enumerate((feed["name"], feed["url"], "✓" if feed["enabled"] else "", when)):
                self.table.setItem(r, c, QTableWidgetItem(text))

    def _row(self) -> int:
        row = self.table.currentRow()
        return row if 0 <= row < len(self._feeds) else -1

    def _save(self) -> None:
        rss.save_feeds(self._feeds, self._path)
        self._feeds = rss.load_feeds(self._path)
        self._fill()

    def add_feed(self) -> None:
        dlg = FeedEditDialog(None, self)
        if dlg.exec() == QDialog.Accepted:
            self._feeds.append(dlg.values())
            self._save()
        dlg.deleteLater()

    def edit_feed(self) -> None:
        row = self._row()
        if row < 0:
            return
        dlg = FeedEditDialog(self._feeds[row], self)
        if dlg.exec() == QDialog.Accepted:
            self._feeds[row] = dlg.values()
            self._save()
        dlg.deleteLater()

    def remove_feed(self) -> None:
        row = self._row()
        if row >= 0:
            del self._feeds[row]
            self._save()

    def check_now(self) -> None:
        if self._check_now:
            self._check_now()
            self.checked.emit()


class RssDialog(QDialog):
    """``RssFeedsPanel`` in a dialog, for the Torrents toolbar."""

    def __init__(self, check_now=None, parent: QWidget | None = None, path=None):
        super().__init__(parent)
        self.setWindowTitle(tr("RSS feeds", "Torrents"))
        self.resize(640, 380)
        outer = QVBoxLayout(self)
        self.panel = RssFeedsPanel(check_now, self, path)
        self.panel.checked.connect(self.close)
        self.table = self.panel.table
        self.add_feed, self.edit_feed = self.panel.add_feed, self.panel.edit_feed
        self.remove_feed, self.check_now = self.panel.remove_feed, self.panel.check_now
        outer.addWidget(self.panel, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton(tr("Close", "Torrents"))
        close.clicked.connect(self.accept)
        row.addWidget(close)
        outer.addLayout(row)


class _CreateWorker(QObject):
    progress = Signal(int, int)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, path: str, out: str, options: dict):
        super().__init__()
        self.path, self.out, self.options = path, out, options

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="mdu-make-torrent").start()

    def _run(self) -> None:
        last = [0.0]

        def report(i: int, n: int) -> None:  # at most a few times a second, not once per piece
            now = time.monotonic()
            if i >= n or now - last[0] >= 0.15:
                last[0] = now
                self.progress.emit(i, n)

        try:
            self.done.emit(T.create_torrent(self.path, self.out, progress=report, **self.options))
        except T.TorrentError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"Could not create the torrent: {exc}")


class CreateTorrentDialog(QDialog):
    """Make a .torrent for a file or folder; optionally start seeding it."""

    created = Signal(dict, bool)  # summary, start seeding
    _busy = False  # hashing is running: the dialog cannot be closed under the worker thread

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Create a torrent", "Torrents"))
        self.resize(560, 520)
        outer = QVBoxLayout(self)
        form = QFormLayout()
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setAccessibleName(tr("File or folder to share", "Torrents"))
        file_btn, folder_btn = QPushButton(tr("File...", "Torrents")), QPushButton(tr("Folder...", "Torrents"))
        file_btn.clicked.connect(lambda: self._pick(False))
        folder_btn.clicked.connect(lambda: self._pick(True))
        for w in (self.path_edit, file_btn, folder_btn):
            path_row.addWidget(w, 1 if w is self.path_edit else 0)
        form.addRow(tr("Share", "Torrents"), path_row)
        self.trackers_edit = QPlainTextEdit()
        self.trackers_edit.setFixedHeight(70)
        self.trackers_edit.setAccessibleName(tr("Trackers, one per line", "Torrents"))
        form.addRow(tr("Trackers (one per line)", "Torrents"), self.trackers_edit)
        self.web_edit = QPlainTextEdit()
        self.web_edit.setFixedHeight(50)
        self.web_edit.setAccessibleName(tr("Web seeds, one per line", "Torrents"))
        form.addRow(tr("Web seeds (one per line)", "Torrents"), self.web_edit)
        self.piece_combo = QComboBox()
        self.piece_combo.addItem(tr("Automatic", "Torrents"), 0)
        for kib in (16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384):
            self.piece_combo.addItem(format_size(kib * 1024), kib)
        self.piece_combo.setAccessibleName(tr("Piece size", "Torrents"))
        form.addRow(tr("Piece size", "Torrents"), self.piece_combo)
        self.version_combo = QComboBox()
        for label, value in (("v1 (most compatible)", "v1"), ("Hybrid (v1 + v2)", "hybrid"), ("v2", "v2")):
            self.version_combo.addItem(label, value)
        self.version_combo.setAccessibleName(tr("Torrent version", "Torrents"))
        form.addRow(tr("Version", "Torrents"), self.version_combo)
        self.comment_edit = QLineEdit()
        self.comment_edit.setAccessibleName(tr("Comment", "Torrents"))
        form.addRow(tr("Comment", "Torrents"), self.comment_edit)
        outer.addLayout(form)
        self.private_check = QCheckBox(tr("Private torrent (no DHT or peer exchange)", "Torrents"))
        self.seed_check = QCheckBox(tr("Start seeding when it is created", "Torrents"))
        self.seed_check.setChecked(True)
        outer.addWidget(self.private_check)
        outer.addWidget(self.seed_check)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        outer.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        outer.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.create_btn = self.buttons.addButton(tr("Create...", "Torrents"), QDialogButtonBox.AcceptRole)
        self.create_btn.clicked.connect(self._create)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self._worker: _CreateWorker | None = None

    def _pick(self, folder: bool) -> None:
        if folder:
            path = QFileDialog.getExistingDirectory(self, tr("Folder to share", "Torrents"))
        else:
            path, _ = QFileDialog.getOpenFileName(self, tr("File to share", "Torrents"))
        if path:
            self.path_edit.setText(path)

    def _create(self) -> None:
        path = self.path_edit.text().strip().strip('"')
        if not path or not os.path.exists(path):
            self.status.setText(tr("Choose an existing file or folder to share.", "Torrents"))
            return
        default = str(Path(path).parent / (Path(path).name + ".torrent"))
        out, _ = QFileDialog.getSaveFileName(
            self, tr("Save the .torrent file", "Torrents"), default, "Torrent files (*.torrent)"
        )
        if not out:
            return
        if not out.lower().endswith(".torrent"):
            out += ".torrent"
        options = {
            "trackers": self.trackers_edit.toPlainText().splitlines(),
            "web_seeds": self.web_edit.toPlainText().splitlines(),
            "piece_size_kib": self.piece_combo.currentData(),
            "version": self.version_combo.currentData(),
            "comment": self.comment_edit.text().strip(),
            "private": self.private_check.isChecked(),
        }
        self._busy = True
        self.buttons.button(QDialogButtonBox.Close).setEnabled(False)
        self.create_btn.setEnabled(False)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.status.setText(tr("Hashing the data...", "Torrents"))
        self._worker = _CreateWorker(path, out, options)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_progress(self, i: int, n: int) -> None:
        self.bar.setRange(0, n)
        self.bar.setValue(i)

    def reject(self) -> None:
        if self._busy:  # Esc and the X land here too
            self.status.setText(tr("Wait until the hashing has finished.", "Torrents"))
            return
        super().reject()

    def _on_done(self, info: dict) -> None:
        self._busy = False
        self.buttons.button(QDialogButtonBox.Close).setEnabled(True)
        self.create_btn.setEnabled(True)
        self.bar.setVisible(False)
        self.status.setText(tr("Created {file}", "Torrents").format(file=info["file"]))
        self.created.emit(
            {**info, "source_path": self.path_edit.text().strip().strip('"')}, self.seed_check.isChecked()
        )
        self.accept()

    def _on_failed(self, message: str) -> None:
        self._busy = False
        self.buttons.button(QDialogButtonBox.Close).setEnabled(True)
        self.create_btn.setEnabled(True)
        self.bar.setVisible(False)
        self.status.setText(message)
