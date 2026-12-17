"""The Feeds destination: RSS feeds for torrents and for videos and audio, in one list."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from core.base import tr
from ui.pages.torrent_dialogs import RssFeedsPanel


class FeedsPage(QWidget):
    """A header, a short explanation and the feed list. Checks run in the Torrents page's background timer
    (``check_now`` asks it to check everything straight away)."""

    def __init__(self, check_now=None, parent: QWidget | None = None, path=None):
        super().__init__(parent)
        self.setObjectName("pageRoot")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(8)
        title = QLabel(tr("Feeds", "Feeds"))
        title.setProperty("role", "headline")
        layout.addWidget(title)
        note = QLabel(
            tr(
                "Follow RSS or Atom feeds. Torrent feeds add torrents to the Torrents page; video and audio feeds "
                "send new items to Downloads. Each feed can have a folder and include/exclude words.",
                "Feeds",
            )
        )
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.panel = RssFeedsPanel(check_now, self, path)
        layout.addWidget(self.panel, 1)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self.panel.reload()  # background checks update "Last check" while this page was hidden
