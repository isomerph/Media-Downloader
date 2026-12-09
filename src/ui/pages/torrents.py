"""Torrents page, add / create dialogs and the torrent settings dialog (Qt side of ``core/downloads/torrent.py``)."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QGuiApplication, QPainter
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
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStyledItemDelegate,
    QStyleOptionViewItem,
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
from core.utils import format_eta, format_size, open_folder
from ui.toolkit import kit as ui_kit
from ui.toolkit.kit import ChipGroup

SORT_ROLE = Qt.UserRole + 5
ID_ROLE = Qt.UserRole + 6

STATE_FILTERS = ("All", "Downloading", "Seeding", "Completed", "Paused", "Queued", "Checking", "Error")
FILTER_STATES = {"Downloading": ("Downloading", "Stalled"), "Checking": ("Checking", "Getting info", "Allocating")}
PRIORITY_CHOICES = ("skip", "low", "normal", "high", "max")


def rate_text(value: float) -> str:
    return "" if value <= 0 else format_size(value) + "/s"


def clock_text(seconds: int) -> str:
    if seconds is None or seconds < 0:
        return "∞"
    return format_eta(seconds)


def when_text(stamp: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)) if stamp else ""


def bytes_text(value) -> str:
    """Like format_size, but 0 is "0 B" (format_size says "Unknown" for it, which is wrong for a transfer count)."""
    return "0 B" if not value else format_size(value)


class PieceMap(QWidget):
    """A strip showing which parts of the torrent have been downloaded: darker is more complete."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._buckets: list[float] = []
        self.setMinimumHeight(18)
        self.setMaximumHeight(18)
        self.setAccessibleName(tr("Piece map", "Torrents"))

    def set_buckets(self, buckets: list[float]) -> None:
        self._buckets = [max(0.0, min(1.0, float(v))) for v in buckets or []]
        done = sum(self._buckets) / len(self._buckets) if self._buckets else 0.0
        self.setAccessibleDescription(f"{done * 100:.0f}%")
        self.update()

    def paintEvent(self, _event) -> None:
        pal = ui_kit.palette()
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            rect = QRect(0, 0, self.width(), self.height())
            track = QColor(pal.get("border", "#888"))
            track.setAlpha(70)
            painter.setPen(Qt.NoPen)
            painter.setBrush(track)
            painter.drawRoundedRect(rect, 4, 4)
            count = len(self._buckets)
            if not count:
                return
            accent = QColor(pal.get("accent", "#6a5af9"))
            painter.setClipRect(rect)
            width = rect.width() / count
            for index, value in enumerate(self._buckets):
                if value <= 0:
                    continue
                shade = QColor(accent)
                shade.setAlpha(int(70 + 185 * value))
                left = int(index * width)
                painter.setBrush(shade)
                painter.drawRect(QRect(left, 0, max(1, int(width + 1)), rect.height()))
        finally:
            painter.end()


# ---------------------------------------------------------------------------
# Settings dialog. Labels, tabs and units for every key in core.downloads.torrent.SETTINGS_TABLE.
# (tab, label, tooltip, suffix). A key missing here would not appear: a test keeps both tables in step.
# ---------------------------------------------------------------------------

SETTING_UI: dict[str, tuple] = {
    "save_path": ("Downloads", "Default save folder", "Where new torrents are saved unless you pick another folder.", ""),
    "incomplete_path": ("Downloads", "Keep incomplete torrents in", "Files are kept here while a torrent downloads, then moved to the save folder. Empty: download straight into the save folder.", ""),
    "add_paused": ("Downloads", "Add new torrents paused", "", ""),
    "preallocate": ("Downloads", "Allocate full file sizes up front", "Reserves the disk space at the start instead of growing files as data arrives.", ""),
    "append_part_suffix": ("Downloads", "Add a suffix to unfinished files", "Not applied by this engine.", ""),
    "sequential_by_default": ("Downloads", "Download in order by default", "Gets pieces from the start of the file first. Good for watching while it downloads; slower for the swarm.", ""),
    "super_seeding_by_default": ("Downloads", "Super-seed new torrents when seeding", "Helps a first seeder share a rare torrent efficiently. Do not use it on torrents that already have many seeds.", ""),
    "extra_trackers_enabled": ("Downloads", "Add these trackers to every new torrent", "", ""),
    "extra_trackers": ("Downloads", "Extra trackers (one per line)", "", ""),
    "skip_patterns": ("Downloads", "Never download files named (one pattern per line)", "For example *.exe or *russian*. A torrent is never left with no files.", ""),
    "tracker_labels": ("Downloads", "Label by tracker (part of tracker address = label, one per line)", "For example tracker.example.org = Movies. New torrents from that tracker get the label (and its save folder) unless you pick one.", ""),
    "label_folders": ("Downloads", "Save folder for a label (label = folder, one per line)", "For example Games = D:/Games. Used when a torrent is added with that label and the folder was not changed.", ""),
    "listen_port": ("Connection", "Port for incoming connections", "0 picks a random port. Forward this port on your router for the best speeds.", ""),
    "network_interface": ("Connection", "Network interface (name or address)", "Bind to one adapter, for example a VPN. Empty uses all of them. Nothing is sent if the adapter is down.", ""),
    "use_ipv6": ("Connection", "Also listen on IPv6", "", ""),
    "upnp": ("Connection", "Open the port with UPnP", "", ""),
    "natpmp": ("Connection", "Open the port with NAT-PMP", "", ""),
    "max_connections": ("Connection", "Connections, all torrents", "0 means no limit.", ""),
    "max_connections_per_torrent": ("Connection", "Connections per torrent", "0 means no limit.", ""),
    "max_uploads": ("Connection", "Upload slots, all torrents", "How many peers you upload to at once. 0 means no limit.", ""),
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
    "proxy_only_for_torrents": ("Connection", "Proxy only for torrents", "The engine's proxy always applies to torrent traffic only.", ""),
    "announce_ip": ("Connection", "Address to tell trackers", "Only if the address trackers see is wrong (for example behind some VPNs). Empty is normal.", ""),
    "download_limit": ("Speed", "Download limit", "0 means no limit.", " KiB/s"),
    "upload_limit": ("Speed", "Upload limit", "0 means no limit. A limit a little under your line's upload speed keeps downloads fast.", " KiB/s"),
    "alt_download_limit": ("Speed", "Alternative download limit", "", " KiB/s"),
    "alt_upload_limit": ("Speed", "Alternative upload limit", "", " KiB/s"),
    "alt_speed_enabled": ("Speed", "Use the alternative limits now", "", ""),
    "alt_speed_schedule": ("Speed", "Use the alternative limits on a schedule", "", ""),
    "alt_speed_days": ("Speed", "Schedule days", "daily, weekdays, weekend, or a list such as mon,wed,fri", ""),
    "alt_speed_start": ("Speed", "Schedule from (HH:MM)", "", ""),
    "alt_speed_end": ("Speed", "Schedule until (HH:MM)", "A window that ends after midnight belongs to the day it starts.", ""),
    "limit_utp": ("Speed", "Apply limits to uTP connections", "", ""),
    "limit_overhead": ("Speed", "Count protocol overhead in the limits", "", ""),
    "limit_lan_peers": ("Speed", "Apply limits to peers on your local network", "Off means local peers are not limited.", ""),
    "dht": ("BitTorrent", "Find peers with DHT", "Turn off for private torrents only if you never use public ones.", ""),
    "pex": ("BitTorrent", "Exchange peers with other peers (PEX)", "Always off for private torrents.", ""),
    "lsd": ("BitTorrent", "Find peers on the local network", "", ""),
    "encryption": ("BitTorrent", "Encryption", "prefer: use it when the other side can; require: refuse plain connections; disable: never.", ""),
    "anonymous_mode": ("BitTorrent", "Anonymous mode", "Hides the client name and version and stops port mapping and local discovery. Use with a proxy.", ""),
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
    "min_free_space_mb": ("BitTorrent", "Keep this much disk free (MB)", "Torrents pause when the drive falls below this, and a .torrent that cannot fit is refused. 0 turns it off.", " MB"),
    "stop_when_complete": ("BitTorrent", "Stop as soon as a download finishes", "No seeding afterwards. Torrents that only seed (ones you created) are not affected. A torrent can override this in its Options tab.", ""),
    "ratio_limit_enabled": ("BitTorrent", "Stop seeding at a share ratio", "", ""),
    "ratio_limit": ("BitTorrent", "Share ratio", "Uploaded divided by downloaded (by the torrent's size when nothing was downloaded).", ""),
    "seed_time_limit_enabled": ("BitTorrent", "Stop seeding after a time", "", ""),
    "seed_time_limit": ("BitTorrent", "Seeding time", "", " min"),
    "limit_action": ("BitTorrent", "When a seeding limit is reached", "", ""),
    "announce_to_all_trackers": ("BitTorrent", "Announce to all trackers in a tier", "", ""),
    "announce_to_all_tiers": ("BitTorrent", "Announce to all tiers", "", ""),
    "disk_threads": ("Advanced", "Disk threads", "", ""),
    "hashing_threads": ("Advanced", "Hashing threads", "Used when checking files.", ""),
    "file_pool_size": ("Advanced", "Open files kept at once", "", ""),
    "disk_queue_mb": ("Advanced", "Write queue", "Data waiting to be written to disk before downloads slow down.", " MiB"),
    "recheck_memory_mb": ("Advanced", "Memory for checking files", "", " MiB"),
    "send_buffer_kib": ("Advanced", "Send buffer", "", " KiB"),
    "peer_turnover_percent": ("Advanced", "Peers replaced per round", "Share of peers swapped out to find faster ones.", " %"),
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
    "ip_filter_path": ("Advanced", "Block list file", "A file of address ranges to refuse (eMule .dat, PeerGuardian or plain ranges).", ""),
    "banned_ips": ("Advanced", "Banned addresses (one per line)", "Addresses or ranges such as 1.2.3.4-1.2.3.9 or 10.0.0.0/24.", ""),
    "resume_save_seconds": ("Advanced", "Save progress every", "Progress is also saved when you close the app.", " s"),
}
TAB_ORDER = ("Downloads", "Connection", "Speed", "BitTorrent", "Advanced")
PATH_KEYS = {"save_path", "incomplete_path", "ip_filter_path"}
MULTILINE_KEYS = {"extra_trackers", "banned_ips", "skip_patterns", "label_folders", "tracker_labels"}
ZERO_MEANS_OFF = {"max_connections", "max_connections_per_torrent", "max_uploads", "max_uploads_per_torrent",
                  "download_limit", "upload_limit", "alt_download_limit", "alt_upload_limit",
                  "max_active_downloads", "max_active_seeds", "max_active_total", "outgoing_port_start", "outgoing_port_end"}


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
        for key, default, kind, low, high in T.SETTINGS_TABLE:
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
            holder.line = line                                      # type: ignore[attr-defined]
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
            if key != "save_path":                                   # the save folder is a choice, not a default
                self._set(key, value)

    def values(self) -> dict:
        return T.normalize_settings({key: self._get(key) for key in self._widgets})


# ---------------------------------------------------------------------------
# Add and create dialogs
# ---------------------------------------------------------------------------

class AddTorrentDialog(QDialog):
    """Magnet links, links to .torrent files and local .torrent files; for one .torrent file, choose its files."""

    def __init__(self, default_folder: str, parent: QWidget | None = None, sources: list[str] | None = None,
                 label_folders: str = ""):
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
        self.choose_check = QCheckBox(tr("Choose which files to download once a magnet link's details arrive", "Torrents"))
        self.choose_check.setChecked(True)
        outer.addWidget(self.choose_check)
        self._boxes = {"paused": self.paused_check, "sequential": self.sequential_check,
                       "force": self.force_check, "choose": self.choose_check}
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
        self._refresh_timer = QTimer(self)                 # not on every keystroke: a path may point at a slow place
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
            pass

    def accept(self) -> None:
        try:
            store = self._store()
            for key, box in self._boxes.items():
                store.setValue(key, box.isChecked())
        except Exception:  # noqa: BLE001
            pass
        super().accept()

    def _pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Choose .torrent files", "Torrents"), "", "Torrent files (*.torrent)")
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
        if (len(sources) != 1 or T.is_magnet(sources[0]) or "://" in sources[0]
                or sources[0].startswith(("\\\\", "//")) or not Path(sources[0]).is_file()):
            return                                       # also never touch a network share just because it was typed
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
        self.note.setText(f"{info['name']}: {len(info['files'])} files, {format_size(info['total'])}"
                          + (" (private torrent)" if info["private"] else ""))

    def file_priorities(self) -> list[int] | None:
        """One value per visible file (0 = skip), or None when every file is wanted or the list is not shown."""
        if self.tree.isHidden() or self.tree.topLevelItemCount() == 0:
            return None
        values = [4 if self.tree.topLevelItem(i).checkState(0) == Qt.Checked else 0
                  for i in range(self.tree.topLevelItemCount())]
        return None if all(values) else values

    def options(self) -> dict:
        folder = self.folder_edit.text().strip()
        mapped = T.label_folder(self._label_folders, self.label_edit.text())
        if mapped and folder == self._default_folder:
            folder = mapped                              # a label with its own folder, and the folder was left alone
        return {"folder": folder, "label": self.label_edit.text().strip(),
                "paused": self.paused_check.isChecked() or None, "sequential": self.sequential_check.isChecked() or None,
                "force_start": self.force_check.isChecked(), "file_priorities": self.file_priorities(),
                "choose_files": self.choose_check.isChecked()}


class ChooseFilesDialog(QDialog):
    """Shown for a magnet link once its file list has arrived: tick the files (or whole folders) to download."""

    def __init__(self, name: str, files: list[dict], parent: QWidget | None = None, chosen: set | None = None,
                 skip_patterns: str = ""):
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
                key = tuple(parts[:depth + 1])
                totals[key] = totals.get(key, 0) + int(entry["size"])
            parent = self.tree.invisibleRootItem()
            for depth, part in enumerate(parts[:-1]):
                key = tuple(parts[:depth + 1])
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
        if chosen is None:                      # a magnet link: Esc or the X only postpones; removing is its own button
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
        self.total_label.setText(tr("{n} of {total} files, {size}", "Torrents").format(
            n=self._count, total=len(self._leaves), size=format_size(self._bytes)))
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
        self.enabled_check = QCheckBox(tr("Check this feed", "Torrents"))
        self.enabled_check.setChecked(feed.get("enabled", True) is not False)
        self.existing_check = QCheckBox(tr("Also add the items already in the feed", "Torrents"))
        self.existing_check.setChecked(bool(feed.get("add_existing")))
        for widget, name in ((self.name_edit, "Name"), (self.url_edit, "Feed address"), (self.include_edit, "Add items that match"),
                             (self.exclude_edit, "Skip items that match"), (self.label_edit, "Label"),
                             (self.folder_edit, "Save folder"), (self.interval_spin, "Check every")):
            widget.setAccessibleName(tr(name, "Torrents"))
            form.addRow(tr(name, "Torrents"), widget)
        hint = QLabel(tr("One pattern per line. A word matches anywhere in the title; use * for a whole-title pattern. "
                         "Leave 'Add items that match' empty to add everything.", "Torrents"))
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
        return {**self._feed, "name": self.name_edit.text().strip(), "url": self.url_edit.text().strip(),
                "include": self.include_edit.toPlainText().strip(), "exclude": self.exclude_edit.toPlainText().strip(),
                "label": self.label_edit.text().strip(), "folder": self.folder_edit.text().strip(),
                "interval_min": self.interval_spin.value(), "enabled": self.enabled_check.isChecked(),
                "add_existing": self.existing_check.isChecked()}


class RssDialog(QDialog):
    """The list of feeds. Changes are saved as they are made; ``check_now`` runs a check straight away."""

    def __init__(self, check_now=None, parent: QWidget | None = None, path=None):
        super().__init__(parent)
        self.setWindowTitle(tr("RSS feeds", "Torrents"))
        self.resize(640, 380)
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
        for text, slot in (("Add...", self.add_feed), ("Edit...", self.edit_feed), ("Remove", self.remove_feed),
                           ("Check now", self.check_now)):
            btn = QPushButton(tr(text, "Torrents"))
            btn.clicked.connect(slot)
            row.addWidget(btn)
        row.addStretch(1)
        close = QPushButton(tr("Close", "Torrents"))
        close.clicked.connect(self.accept)
        row.addWidget(close)
        outer.addLayout(row)
        self._fill()

    def _fill(self) -> None:
        self.table.setRowCount(len(self._feeds))
        for r, feed in enumerate(self._feeds):
            when = (time.strftime("%Y-%m-%d %H:%M", time.localtime(feed["last_checked"])) if feed["last_checked"]
                    else tr("never", "Torrents"))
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
            self.close()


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

        def report(i: int, n: int) -> None:                      # at most a few times a second, not once per piece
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

    created = Signal(dict, bool)        # summary, start seeding
    _busy = False                       # hashing is running: the dialog cannot be closed under the worker thread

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
        out, _ = QFileDialog.getSaveFileName(self, tr("Save the .torrent file", "Torrents"), default, "Torrent files (*.torrent)")
        if not out:
            return
        if not out.lower().endswith(".torrent"):
            out += ".torrent"
        options = {
            "trackers": self.trackers_edit.toPlainText().splitlines(), "web_seeds": self.web_edit.toPlainText().splitlines(),
            "piece_size_kib": self.piece_combo.currentData(), "version": self.version_combo.currentData(),
            "comment": self.comment_edit.text().strip(), "private": self.private_check.isChecked(),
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
        if self._busy:                                   # Esc and the X land here too
            self.status.setText(tr("Wait until the hashing has finished.", "Torrents"))
            return
        super().reject()

    def _on_done(self, info: dict) -> None:
        self._busy = False
        self.buttons.button(QDialogButtonBox.Close).setEnabled(True)
        self.create_btn.setEnabled(True)
        self.bar.setVisible(False)
        self.status.setText(tr("Created {file}", "Torrents").format(file=info["file"]))
        self.created.emit({**info, "source_path": self.path_edit.text().strip().strip('"')}, self.seed_check.isChecked())
        self.accept()

    def _on_failed(self, message: str) -> None:
        self._busy = False
        self.buttons.button(QDialogButtonBox.Close).setEnabled(True)
        self.create_btn.setEnabled(True)
        self.bar.setVisible(False)
        self.status.setText(message)


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

class ProgressDelegate(QStyledItemDelegate):
    """Draws a thin bar behind the percentage text."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        value = index.data(SORT_ROLE)
        if not isinstance(value, (int, float)):
            return super().paint(painter, option, index)
        palette = ui_kit.palette()
        painter.save()
        try:
            rect = option.rect.adjusted(4, 5, -4, -5)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["border"]))
            painter.drawRoundedRect(rect, 4, 4)
            fill = QRect(rect.left(), rect.top(), int(rect.width() * max(0.0, min(100.0, value)) / 100.0), rect.height())
            painter.setBrush(QColor(palette["accent"]))
            painter.drawRoundedRect(fill, 4, 4)
            painter.setPen(QColor(palette["fg"]))
            painter.drawText(rect, Qt.AlignCenter, f"{value:.1f}%")
        finally:
            painter.restore()

    def sizeHint(self, option, index) -> QSize:
        return QSize(120, 26)


class _SortItem(QTableWidgetItem):
    def __lt__(self, other) -> bool:                              # numbers sort as numbers, text as text
        a, b = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return str(a if a is not None else self.text()).lower() < str(b if b is not None else other.text()).lower()


COLUMNS = (("#", "queue_position", 40), ("Name", "name", 280), ("Size", "size", 80), ("Progress", "progress", 130),
           ("Status", "state", 90), ("Seeds", "seeds", 60), ("Peers", "peers", 60), ("Down", "down_rate", 85),
           ("Up", "up_rate", 85), ("ETA", "eta", 70), ("Ratio", "ratio", 60), ("Label", "label", 90),
           ("Added", "added_on", 125))


class TorrentsPage(QWidget):
    """Torrent list on top, details below, and the controls a torrent client has."""

    rss_found = Signal(list)                 # [(feed, new items)] from the background check
    message = Signal(str)                    # something short to show in the status bar
    torrent_finished = Signal(str)           # name, for a notification
    history_entry = Signal(dict)             # a finished torrent, for the History page
    show_in_history = Signal(str)            # a torrent's name, to look it up on the History page
    _add_done = Signal(object)               # (outcomes, options, callback) from the background add

    def __init__(self, hub, default_folder=lambda: "", parent: QWidget | None = None):
        super().__init__(parent)
        self.hub = hub
        self._default_folder = default_folder
        self._rows: dict[str, int] = {}
        self._row_info: dict[str, dict] = {}
        self._asking = False
        self._deferred: set = set()          # magnet torrents whose file choice was postponed this session
        self._closing = False
        self._rss_path = None
        self.background_adds = True          # links to .torrent files are fetched off the UI thread (tests may turn it off)
        from core.base import update_stats
        self.record_stats = update_stats                     # tests replace this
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
        self.missing = QLabel(tr(
            "BitTorrent needs the libtorrent package. Install it with:  pip install libtorrent  and restart the app.", "Torrents"))
        self.missing.setWordWrap(True)
        self.missing.setVisible(self._unavailable)
        self.missing.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outer.addWidget(self.missing)

        bar = ui_kit.FlowLayout(h_spacing=8, v_spacing=6)       # wraps instead of squeezing the labels
        self.buttons: dict[str, QPushButton] = {}
        # One primary action, the selection actions, and a More menu for the rest. Every button stays in
        # `self.buttons` (hidden ones are driven by the menu) so code and tests keep one place to look.
        shown = ("add", "resume", "pause", "remove")
        for key, text, tip in (
                ("add", "Add torrent", "Add magnet links or .torrent files"), ("create", "Create...", "Make a .torrent for a file or folder"),
                ("resume", "Resume", "Start the selected torrents"), ("pause", "Pause", "Pause the selected torrents"),
                ("stopseed", "Stop seeding", "Stop the selected finished torrents from seeding"),
                ("force", "Force start", "Start now, ignoring the queue limits"), ("remove", "Remove...", "Remove the selected torrents"),
                ("recheck", "Recheck", "Check the files on disk again"), ("alt", "Alt speed", "Switch the alternative speed limits"),
                ("rss", "RSS...", "Feeds that add torrents automatically"),
                ("settings", "Settings...", "All torrent settings")):
            btn = ui_kit.IconPushButton(tr(text, "Torrents"), "plus" if key == "add" else None,
                                        "accent" if key == "add" else None, 16)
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
        self.filter_combo.setVisible(False)          # the chips below drive it, so existing code keeps one source of truth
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
            "download", tr("No torrents yet", "Torrents"),
            tr("Add a magnet link or a .torrent file to start. You can also drop them on the window.", "Torrents"),
            tr("Add magnet link", "Torrents"), self.add_dialog)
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
        for key in ("resume", "pause", "stopseed", "force", "remove", "recheck", "add", "create", "alt", "rss", "settings"):
            b[key].setEnabled(not self._unavailable or key == "settings")
            if key in self.more_actions:
                self.more_actions[key].setEnabled(b[key].isEnabled())
        self._update_actions()
        self._update_empty_state()

    def _open_torrent_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, tr("Open .torrent file", "Torrents"), "",
                                                tr("Torrent files (*.torrent);;All files (*)", "Torrents"))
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
            (tr("Transfer", "Torrents"), (("state", "Status"), ("done", "Downloaded"), ("uploaded", "Uploaded"),
                                          ("ratio", "Share ratio"), ("availability", "Availability"),
                                          ("time", "Time active"), ("error", "Error"))),
            (tr("Torrent", "Torrents"), (("name", "Name"), ("save_path", "Saved in"), ("size", "Size"),
                                         ("pieces", "Pieces"), ("added", "Added"), ("completed", "Completed"),
                                         ("hash", "Info hash"), ("comment", "Comment"))),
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
                value.setTextFormat(Qt.PlainText)               # a torrent's name and comment come from strangers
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
        self.trackers_table.setHorizontalHeaderLabels([tr(c, "Torrents") for c in ("Tracker", "Tier", "Status", "Seeds", "Peers", "Message")])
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
        self.peers_table.setHorizontalHeaderLabels([tr(c, "Torrents") for c in (
            "Address", "Client", "Progress", "Down", "Up", "Connection", "Flags", "Country")])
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
            self.priority_combo.addItem(tr(name.capitalize() if name != "skip" else "Do not download", "Torrents"), name)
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
        note = QLabel(tr("For the ratio and time limits, -1 means no limit and the lowest value means use the general setting.", "Torrents"))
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
        dlg = AddTorrentDialog(self._default_folder() or self.hub.settings().get("save_path", ""), self,
                               sources if isinstance(sources, list) else None,
                               label_folders=str(self.hub.settings().get("label_folders", "")))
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
        box.setDefaultButton(QMessageBox.Cancel)               # Enter must not delete torrents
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
                [item["link"] for item in items], label=feed.get("label", ""), folder=feed.get("folder", ""),
                done=lambda outcomes, feed=feed, items=items: self._rss_added(feed, items, outcomes))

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
            return                      # do not start the engine just because a timer fired on a page nobody opened
        engine = self.engine()
        if engine is None:
            return
        rows = engine.torrents()
        self._row_info = {t["id"]: t for t in rows}
        self.table.setSortingEnabled(False)
        self._rows = {item.data(ID_ROLE): r for r in range(self.table.rowCount())
                      if (item := self.table.item(r, 1)) is not None}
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
            elif event["type"] in ("error", "limit_pause", "limit_remove", "low_disk", "disk_resumed", "virus", "network"):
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
            self.history_entry.emit({
                "title": name, "website": "BitTorrent", "format": "Torrent", "status": "Completed",
                "size": bytes_text(int(row.get("size") or 0)), "size_bytes": int(row.get("size") or 0),
                "folder": folder, "file_path": str(Path(folder) / name) if folder and name else None,
                "url": str(row.get("magnet") or self._magnet_of(row.get("id"))), "video_id": None,
            })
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
            on = bool(flags[key]) and has                 # act on the selection only
            self.buttons[key].setEnabled(on)
            if key in self.more_actions:
                self.more_actions[key].setEnabled(on)
        self.buttons["remove"].setEnabled(has)

    def _count_in_statistics(self, success: bool, row: dict) -> None:
        """Torrents are part of the download statistics (totals, bytes, time, top sites)."""
        try:
            self.record_stats(success, int(row.get("size") or 0) if success else 0, float(row.get("active_seconds") or 0),
                              "BitTorrent", "Torrent")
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
            dialog = ChooseFilesDialog(info["name"], info["files"], self,
                                       skip_patterns=str(self.hub.settings().get("skip_patterns", "")))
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
                    self._deferred.add(ident)           # Esc or "Decide later": ask again only from the menu
                    self.message.emit(tr("The torrent waits for you. Use Choose files... in its menu to start it.", "Torrents"))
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
            text, sort = "", float(value)                         # the delegate draws the percentage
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
            f"DHT {g['dht_nodes']} nodes   ·   port {g['listen_port']}{alt}")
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
        scan_text = {"clean": tr("scanned, clean", "Torrents"), "infected": tr("scan flagged a file", "Torrents"),
                     "running": tr("scanning...", "Torrents"),
                     "interrupted": tr("scan interrupted", "Torrents")}.get(d.get("scan_status", ""), "")
        if d.get("waiting_for_disk"):
            scan_text = tr("paused: low disk space", "Torrents")
        put("state", d["state"] + (f" ({scan_text})" if scan_text else ""))
        put("time", f"{clock_text(d['active_seconds'])} ({tr('seeding', 'Torrents')} {clock_text(d['seeding_seconds'])})")
        put("added", when_text(d["added_on"]), hide_empty=True)
        put("completed", when_text(d["completed_on"]), hide_empty=True)
        put("pieces", f"{d['pieces']['have']} / {d['pieces']['total']}" + (
            f" × {format_size(info['piece_length'])}" if info.get("piece_length") else ""))
        put("hash", info.get("info_hash", d["id"]))
        put("comment", info.get("comment", ""), hide_empty=True)
        put("error", d["error"], hide_empty=True)
        self.general_progress.setValue(int(round(max(0.0, min(100.0, float(d["progress"]))) * 10)))
        self.piece_bar.set_buckets(d["pieces"]["map"])
        self._fill_trackers(d["trackers"])
        self._fill_peers(d["peer_list"])
        if force or self.tabs.currentIndex() == 3 or self.files_tree.topLevelItemCount() == 0:
            self._fill_files(d["files"])                 # a long file list is only rebuilt while its tab is showing
        if self._options_loaded_for != d["id"]:                       # fill the editors once per selection, not on every tick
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
            values = (row["url"], str(row["tier"]), row["status"], "" if row["seeds"] < 0 else str(row["seeds"]),
                      "" if row["peers"] < 0 else str(row["peers"]), row["message"])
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
            values = (p["address"], p["client"], f"{p['progress']:.0f}%", rate_text(p["down_rate"]), rate_text(p["up_rate"]),
                      p["connection"], p["flags"], p["country"])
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
            for c, text in enumerate((f["path"], format_size(f["size"]), f"{pct}%", tr(f["priority_name"], "Torrents"))):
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
            engine.set_limits(ident, download_kib=self.opt_down.value(), upload_kib=self.opt_up.value(),
                              max_connections=self.opt_conn.value())
            engine.set_seeding_rules(ident, ratio=0.0 if self.opt_stop_done.isChecked() else (self.opt_ratio.value() if self.opt_ratio.value() > 0 or self.opt_ratio.value() == -1 else T.USE_GLOBAL),
                                     minutes=self.opt_minutes.value())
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
        text, ok = QInputDialog.getMultiLineText(self, tr("Add trackers", "Torrents"), tr("One tracker address per line:", "Torrents"))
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
        urls = [self.trackers_table.item(i.row(), 0).text() for i in self.trackers_table.selectionModel().selectedRows()]
        if urls:
            engine.remove_trackers(ident, urls)
            self._refresh_detail(force=True)

    def _add_peer(self) -> None:
        ident, engine = self._one(), self.engine()
        if not ident or engine is None:
            return
        text, ok = QInputDialog.getText(self, tr("Add peer", "Torrents"), tr("Address and port, for example 192.168.1.5:6881", "Torrents"))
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
            self.hub.update_settings(engine.settings)            # keep the ban across restarts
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
        entries = [("Resume", lambda: self._each("resume"), flags["resume"]), ("Pause", lambda: self._each("pause"), flags["pause"]),
                   ("Stop seeding", lambda: self._each("stop-seeding"), flags["stopseed"]),
                   ("Force start", lambda: self._each("force-start"), flags["force"]),
                   ("Retry", self._retry, flags["retry"]), None,
                   ("Recheck", lambda: self._each("recheck")), ("Announce to trackers", lambda: self._each("reannounce")), None,
                   ("Choose files...", self._choose_files), ("Open folder", self._open_folder),
                   ("Show in History", self._show_in_history, flags["finished"]),
                   ("Add to History", self._add_selected_to_history, flags["finished"]), ("Copy magnet link", self._copy_magnet),
                   ("Export .torrent...", self._export), ("Set location...", self._move), None]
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
        for where, text in (("top", "Move to top"), ("up", "Move up"), ("down", "Move down"), ("bottom", "Move to bottom")):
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
            if awaiting:                                 # a magnet that was waiting for this choice: start it now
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
        text, ok = QInputDialog.getText(self, tr("Label", "Torrents"), tr("Label for the selected torrents:", "Torrents"))
        if ok:
            self._each("label", {"label": text})

    def shutdown(self) -> None:
        """Stop refreshing and save every torrent's progress (called when the app closes)."""
        self._closing = True                 # a feed check that ends now must not start the engine again
        self.timer.stop()
        self.rss_timer.stop()
        self.hub.shutdown()
