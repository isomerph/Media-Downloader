"""Phase 4 windows: "Send from phone" (pairing code and QR) and "Privacy and statistics" (all local)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.base import tr
from core.net import pairing
from core.system import privacy


class QrWidget(QWidget):
    """Draws a QR matrix in black on white, always with a white margin so phones can read it in dark mode too."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.matrix: list[list[bool]] | None = None
        self.setMinimumSize(QSize(220, 220))
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAccessibleName(tr("QR code", "MainWindow"))

    def set_matrix(self, matrix: list[list[bool]] | None, description: str = "") -> None:
        self.matrix = matrix
        self.setAccessibleDescription(description)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        if not self.matrix:
            return
        n = len(self.matrix)
        cell = max(1, min(self.width(), self.height()) // n)
        offset_x, offset_y = (self.width() - cell * n) // 2, (self.height() - cell * n) // 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#000000"))
        for y, row in enumerate(self.matrix):
            for x, dark in enumerate(row):
                if dark:
                    painter.drawRect(offset_x + x * cell, offset_y + y * cell, cell, cell)


class PairDialog(QDialog):
    """``set_lan(bool)`` switches network access on or off and returns an error text or ``""``."""

    def __init__(
        self,
        book: pairing.PairingBook,
        port: int,
        lan_on: bool,
        set_lan: Callable[[bool], str],
        parent: QWidget | None = None,
        addresses: list[str] | None = None,
        https_on: bool = False,
        set_https: Callable[[bool], str] | None = None,
        fingerprint: Callable[[], str] | None = None,
        local_links_on: bool = False,
        set_local_links: Callable[[bool], None] | None = None,
    ):
        super().__init__(parent)
        self.book, self.port, self._set_lan = book, port, set_lan
        self._set_local_links = set_local_links
        self._set_https, self._fingerprint, self.https_on = set_https, fingerprint, https_on
        self.addresses = pairing.lan_addresses() if addresses is None else addresses
        self.url = ""
        self.setWindowTitle(tr("Send from phone", "MainWindow"))
        self.setMinimumWidth(420)
        col = QVBoxLayout(self)
        intro = QLabel(
            tr(
                "Scan the code with your phone's camera while it is on the same Wi-Fi. The page that opens lets you send links to this PC and pause or resume downloads. Nothing else.",
                "MainWindow",
            )
        )
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.lan_check = QCheckBox(tr("Let phones and other computers on my network connect", "MainWindow"))
        self.lan_check.setChecked(lan_on)
        self.lan_check.toggled.connect(self._lan_toggled)
        col.addWidget(self.lan_check)
        self.https_check = QCheckBox(tr("Encrypt the connection (HTTPS)", "MainWindow"))
        self.https_check.setChecked(https_on)
        self.https_check.setVisible(set_https is not None)
        self.https_check.toggled.connect(self._https_toggled)
        col.addWidget(self.https_check)
        self.local_check = QCheckBox(tr("Allow local-network links from phones and the extension", "MainWindow"))
        self.local_check.setToolTip(
            tr(
                "Off: links that point at this computer, your router or other devices at home are refused when they come from a phone or the browser extension.",
                "MainWindow",
            )
        )
        self.local_check.setChecked(local_links_on)
        self.local_check.setVisible(set_local_links is not None)
        self.local_check.toggled.connect(lambda on: self._set_local_links(on) if self._set_local_links else None)
        col.addWidget(self.local_check)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setProperty("role", "caption")
        col.addWidget(self.note)
        self.qr = QrWidget()
        col.addWidget(self.qr, 0, Qt.AlignHCenter)
        self.url_label = QLabel()
        self.url_label.setWordWrap(True)
        self.url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(self.url_label)
        self.readonly_check = QCheckBox(
            tr("Make the next code view-only (can look, cannot change anything)", "MainWindow")
        )
        col.addWidget(self.readonly_check)
        devices_label = QLabel(tr("Paired devices", "MainWindow"))
        devices_label.setProperty("role", "caption")
        col.addWidget(devices_label)
        self.device_list = QListWidget()
        self.device_list.setMaximumHeight(110)
        self.device_list.setAccessibleName(tr("Paired devices", "MainWindow"))
        self.device_list.itemSelectionChanged.connect(self._sync_buttons)
        col.addWidget(self.device_list)
        row = QHBoxLayout()
        self.new_btn = QPushButton(tr("New code", "MainWindow"))
        self.new_btn.clicked.connect(self.new_code)
        self.remove_btn = QPushButton(tr("Remove selected", "MainWindow"))
        self.remove_btn.clicked.connect(self.forget_selected)
        self.forget_btn = QPushButton(tr("Forget all devices", "MainWindow"))
        self.forget_btn.clicked.connect(self.forget_all)
        close = QPushButton(tr("Close", "MainWindow"))
        close.clicked.connect(self.accept)
        row.addWidget(self.new_btn)
        row.addWidget(self.remove_btn)
        row.addWidget(self.forget_btn)
        row.addStretch(1)
        row.addWidget(close)
        col.addLayout(row)
        self._sync()

    def _sync_buttons(self) -> None:
        self.remove_btn.setEnabled(bool(self.device_list.selectedItems()))
        self.forget_btn.setEnabled(self.device_list.count() > 0)

    def _refresh_devices(self) -> None:
        """One row per paired device. The list shows a short id (the book never hands out tokens) and when it ends."""
        import time as _time

        self.device_list.clear()
        now = _time.time()
        for device in self.book.devices():
            days = max(0.0, (device["expires"] - now) / 86400)
            text = tr("Device {id} \u00b7 ends in {days:.0f} days", "MainWindow").format(id=device["id"], days=days)
            if device["read_only"]:
                text += tr(" \u00b7 view-only", "MainWindow")
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, device["id"])
            self.device_list.addItem(item)
        self._sync_buttons()

    def forget_selected(self) -> int:
        count = 0
        for item in self.device_list.selectedItems():
            if self.book.revoke(item.data(Qt.UserRole)):
                count += 1
        self._sync()
        return count

    def _sync(self) -> None:
        self._refresh_devices()
        on = self.lan_check.isChecked()
        self.new_btn.setEnabled(on and bool(self.addresses))
        if not on:
            self.note.setText(
                tr(
                    "Network access is off. Switch it on to make a code. Windows may ask whether to allow the app through its firewall: allow it on private networks only.",
                    "MainWindow",
                )
            )
        elif not self.addresses:
            self.note.setText(
                tr("No network address was found. Connect to Wi-Fi or a cable and reopen this window.", "MainWindow")
            )
        else:
            n = self.book.count()
            if self.https_on:
                text = tr(
                    "{n} device(s) paired. Codes last {days} days or until you close the app. The connection is encrypted with a certificate made on this computer: the phone's browser will warn once; compare its fingerprint with {fp}.",
                    "MainWindow",
                )
                fp = self._fingerprint() if self._fingerprint else ""
                self.note.setText(text.format(n=n, days=pairing.PAIRING_DAYS, fp=fp or "?"))
            else:
                self.note.setText(
                    tr(
                        "{n} device(s) paired. Codes last {days} days or until you close the app. The connection is not encrypted: use this on a network you trust.",
                        "MainWindow",
                    ).format(n=n, days=pairing.PAIRING_DAYS)
                )

    def _https_toggled(self, on: bool) -> None:
        error = self._set_https(on) if self._set_https else ""
        if error:
            blocker = self.https_check.blockSignals(True)
            self.https_check.setChecked(not on)
            self.https_check.blockSignals(blocker)
            self.note.setText(error)
            return
        self.https_on = on
        self.qr.set_matrix(None)  # an earlier code points at the old scheme
        self.url_label.setText("")
        self.url = ""
        self._sync()

    def _lan_toggled(self, on: bool) -> None:
        error = self._set_lan(on)
        if error:
            blocker = self.lan_check.blockSignals(True)
            self.lan_check.setChecked(not on)
            self.lan_check.blockSignals(blocker)
            self.note.setText(error)
            return
        if not on:
            self.qr.set_matrix(None)
            self.url_label.setText("")
            self.url = ""
        self._sync()

    def new_code(self) -> str:
        token = self.book.create(read_only=self.readonly_check.isChecked())
        self.url = (
            pairing.pairing_url(self.addresses[0], self.port, token, secure=self.https_on) if self.addresses else ""
        )
        matrix = pairing.qr_matrix(self.url) if self.url else None
        self.qr.set_matrix(matrix, tr("Opens the phone page for this computer", "MainWindow"))
        if matrix is None and self.url:
            self.url_label.setText(
                self.url
                + "\n"
                + tr(
                    "(Install the 'segno' package to show a QR code; type this address on the phone instead.)",
                    "MainWindow",
                )
            )
        else:
            self.url_label.setText(self.url)
        self._sync()
        return self.url

    def forget_all(self) -> int:
        count = self.book.revoke_all()
        self.qr.set_matrix(None)
        self.url_label.setText("")
        self.url = ""
        self._sync()
        return count


class PrivacyDialog(QDialog):
    """The privacy text, every extension permission in plain words, and the local statistics."""

    def __init__(
        self,
        manifest_path: Path,
        stats: dict,
        data_folder: Path,
        parent: QWidget | None = None,
        open_folder: Callable[[Path], object] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Privacy and statistics", "MainWindow"))
        self.setMinimumSize(560, 520)
        col = QVBoxLayout(self)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName(tr("Privacy and statistics", "MainWindow"))
        self.text.setPlainText(self.build_text(manifest_path, stats, data_folder))
        col.addWidget(self.text)
        row = QHBoxLayout()
        self.folder_btn = QPushButton(tr("Open data folder", "MainWindow"))
        self.folder_btn.clicked.connect(lambda: (open_folder or _open_folder)(data_folder))
        close = QPushButton(tr("Close", "MainWindow"))
        close.clicked.connect(self.accept)
        row.addWidget(self.folder_btn)
        row.addStretch(1)
        row.addWidget(close)
        col.addLayout(row)

    @staticmethod
    def build_text(manifest_path: Path, stats: dict, data_folder: Path) -> str:
        try:
            s = privacy.summarize(stats)
        except (TypeError, ValueError, AttributeError):
            s = privacy.summarize(None)
        lines = [
            tr("PRIVACY", "MainWindow"),
            privacy.PRIVACY_TEXT,
            "",
            tr("BROWSER EXTENSION PERMISSIONS", "MainWindow"),
        ]
        try:
            for row in privacy.extension_permissions(manifest_path):
                lines.append(f"- {row['permission']} ({row['kind']}): {row['words']}")
        except (OSError, ValueError, TypeError, AttributeError):
            lines.append(tr("The extension folder was not found.", "MainWindow"))
        lines += [
            "",
            tr("YOUR STATISTICS (counted on this computer, never sent)", "MainWindow"),
            tr("Downloads: {t} ({ok} finished, {bad} failed)", "MainWindow").format(
                t=s["total"], ok=s["successful"], bad=s["failed"]
            ),
        ]
        if s["success_rate"] is not None:
            lines.append(tr("Success rate: {r}%", "MainWindow").format(r=s["success_rate"]))
        lines.append(tr("Downloaded in total: {b}", "MainWindow").format(b=privacy.human_bytes(s["bytes"])))
        for site, count in s["top_sites"]:
            lines.append(f"  {site}: {count}")
        lines += ["", tr("Everything the app keeps is in: {p}", "MainWindow").format(p=data_folder)]
        return "\n".join(lines)


def _open_folder(path: Path) -> None:
    from core.utils import open_folder

    open_folder(str(path))
