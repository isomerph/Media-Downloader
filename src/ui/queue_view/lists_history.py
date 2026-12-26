"""Download history tab: cards view (default) plus a compact table view.

Split out of lists.py; everything here is still importable from lists."""

import csv
import math
import os
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    HISTORY_SEARCH_DEBOUNCE_MS,
    load_history,
    save_history,
    tr,
)
from core.downloads import services as library
from core.downloads import services as library_thumbs
from core.downloads.services import heavy_pool
from core.history.history_entry import HistoryEntry
from core.processing.media import _csv_safe_cell
from core.system.atomic_file import atomic_open
from core.utils import (
    format_size,
    open_file,
    open_folder,
    reveal_file,
)
from ui.queue_view.facade import FacadeProxy
from ui.queue_view.lists_history_card import (
    HistoryCard,
)
from ui.system.tools import run_in_background
from ui.toolkit import kit as ui_kit

# Former module names resolve through the facade at call time.
library_dialogs = FacadeProxy()


# 2.5: minimal extension sets used to relabel "Open File" as "Play".
# Kept local rather than importing media_tools.VIDEO_EXTENSIONS /
# AUDIO_EXTENSIONS because media_tools pulls in workers / subprocess
# plumbing that this widget has no need for at import time.
_VIDEO_EXTS = frozenset(
    {
        ".mp4",
        ".mkv",
        ".webm",
        ".mov",
        ".avi",
        ".flv",
        ".m4v",
        ".ts",
        ".wmv",
        ".mpg",
        ".mpeg",
        ".3gp",
        ".ogv",
    }
)
_AUDIO_EXTS = frozenset(
    {
        ".mp3",
        ".m4a",
        ".aac",
        ".opus",
        ".ogg",
        ".oga",
        ".flac",
        ".wav",
        ".wma",
    }
)


def _muted_plain(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.PlainText)
    lbl.setProperty("role", "muted")
    return lbl


def _entry_status_display(entry: HistoryEntry) -> str:
    """Translated text for a history entry's Status column. The stored
    "status" field stays a plain constant for filtering/comparison;
    this is the one place it's turned into what the user actually reads."""
    status = entry.get("status", "")
    if status == "Completed":
        return tr("Completed", "HistoryWidget")
    if status == "Canceled":
        return tr("Canceled", "HistoryWidget")
    if status == "Failed":
        category = entry.get("error_category")
        if category:
            from core.utils import translated_error_title

            title = translated_error_title(category)
            if not title:
                return tr("Failed", "HistoryWidget")
            return tr("Failed: {title}", "HistoryWidget").format(title=title)
        return tr("Failed", "HistoryWidget")
    return status or tr("Unknown", "HistoryWidget")


def _verification_display(entry: HistoryEntry, reverifying: bool = False) -> tuple:
    """(text, color) for an entry's Verified column (table view).

    Colors come from the current theme's palette, not hard-coded hex -
    the previous "#49454F" muted grey was ~2:1 against the dark
    theme's surface and effectively invisible there, and the greens /
    reds / ambers were the *light* theme's - already at their most
    saturated on the theme where they needed to be brightest, and
    still legible on dark but not harmonised with it."""
    palette = ui_kit.palette()
    if reverifying:
        return tr("Verifying...", "HistoryWidget"), palette["muted"]
    status = entry.get("verification_status")
    if status == "passed":
        return "\u2713 " + tr("Verified", "HistoryWidget"), palette["success"]
    if status == "failed":
        return "\u26a0 " + tr("Failed", "HistoryWidget"), palette["danger"]
    if status == "unavailable":
        return "\u2013 " + tr("Could not run", "HistoryWidget"), palette["warning"]
    if status == "skipped":
        return "\u2013 " + tr("Skipped", "HistoryWidget"), palette["muted"]
    return "\u2014", palette["muted"]


def _verification_status_text(status: str) -> str:
    return {
        "passed": tr("Passed", "HistoryWidget"),
        "failed": tr("Failed", "HistoryWidget"),
        "unavailable": tr("Could not run", "HistoryWidget"),
        "skipped": tr("Skipped by rule", "HistoryWidget"),
    }.get(status, status or tr("Unknown", "HistoryWidget"))


def _reverify_paths(paths: list) -> list:
    """Worker-thread job: verify each file in turn, returning one result
    dict per path (same order)."""
    from core.processing.media import verify_media_file

    return [verify_media_file(path) for path in paths]


class VerificationHistoryDialog(QDialog):
    """Every recorded verification check for one history entry, newest first."""

    def __init__(self, entry: HistoryEntry, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Verification history", "HistoryWidget"))
        self.resize(760, 380)
        layout = QVBoxLayout(self)

        title = QLabel(str(entry.get("title", "")))
        title.setTextFormat(Qt.PlainText)
        title.setProperty("role", "title")
        title.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(_muted_plain(entry.get("file_path") or tr("No file path recorded.", "HistoryWidget")))

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(
            [
                tr("Checked", "HistoryWidget"),
                tr("Result", "HistoryWidget"),
                tr("SHA-256", "HistoryWidget"),
                tr("Notes", "HistoryWidget"),
            ]
        )
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 130)
        self.tree.setColumnWidth(1, 110)
        self.tree.setColumnWidth(2, 190)
        records = list(entry.get("verification_history") or [])
        for record in reversed(records):
            notes = record.get("error") or ""
            if record.get("changed"):
                notes = tr("File contents changed since the previous check.", "HistoryWidget") + (
                    " " + notes if notes else ""
                )
            sha = record.get("sha256") or ""
            item = QTreeWidgetItem(
                [
                    record.get("checked_at", ""),
                    _verification_status_text(record.get("status", "")),
                    (sha[:16] + "...") if sha else "",
                    notes,
                ]
            )
            item.setToolTip(2, sha)
            item.setToolTip(3, notes)
            self.tree.addTopLevelItem(item)
        if not records:
            self.tree.addTopLevelItem(
                QTreeWidgetItem(
                    [
                        "",
                        tr("No checks recorded", "HistoryWidget"),
                        "",
                        "",
                    ]
                )
            )
        layout.addWidget(self.tree, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.copy_sha_btn = QPushButton(tr("Copy SHA-256", "HistoryWidget"))
        self.copy_sha_btn.setEnabled(bool(entry.get("file_sha256")))
        self.copy_sha_btn.clicked.connect(lambda: QApplication.clipboard().setText(entry.get("file_sha256") or ""))
        buttons.addWidget(self.copy_sha_btn)
        close_btn = QPushButton(tr("Close", "HistoryWidget"))
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        # L10: defer-free on close — this dialog is re-opened from the
        # history context menu repeatedly and would otherwise stay
        # parented to the main window forever.
        self.finished.connect(self.deleteLater)


class HistoryWidget(QWidget):
    redownload_requested = Signal(list)
    history_action_requested = Signal(str, dict)
    # Emitted after "Clear history" with the removed entries, so the
    # window can offer Undo (restore_history puts them back).
    history_cleared = Signal(list)

    CARD_PAGE = 100
    VIEW_CARDS = "cards"
    VIEW_TABLE = "table"
    VIEW_GRID = "grid"
    GRID_ICON = QSize(176, 100)
    MAX_THUMB_JOBS = 3

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.history: list[dict] = load_history()
        # Entries written by older versions may lack an id (or share one);
        # every id-based action would then hit all of them at once.
        seen_ids = set()
        for _entry in self.history:
            _eid = _entry.get("id")
            if not isinstance(_eid, str) or not _eid or _eid in seen_ids:
                _eid = uuid.uuid4().hex[:12]
                _entry["id"] = _eid
            seen_ids.add(_eid)
        self._reverifying_ids: set = set()
        self._cards: dict[str, HistoryCard] = {}
        self._selected_entry_id: str | None = None
        self._view_mode: str = self.VIEW_CARDS
        self._card_limit = self.CARD_PAGE
        self._tree_stale = True
        self._card_rows: list[dict] = []
        self._more_cards_btn: QPushButton | None = None
        self._build()
        self._refresh()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)

        toolbar = QHBoxLayout()
        title = QLabel(tr("Download history", "HistoryWidget"))
        title.setProperty("role", "title")
        toolbar.addWidget(title)

        self.count_label = QLabel(tr("0 items", "HistoryWidget"))
        self.count_label.setProperty("role", "chip")
        self.count_label.setSizePolicy(
            QSizePolicy.Maximum, QSizePolicy.Fixed
        )  # natural height, so the pill is not stretched
        toolbar.addWidget(self.count_label, 0, Qt.AlignVCenter)
        toolbar.addStretch(1)

        # Cards / Table toggle.
        self.view_toggle = QWidget()
        self.view_toggle.setObjectName("historyViewToggle")
        toggle_layout = QHBoxLayout(self.view_toggle)
        toggle_layout.setContentsMargins(2, 2, 2, 2)
        toggle_layout.setSpacing(2)

        self.cards_view_btn = QToolButton()
        self.cards_view_btn.setText(tr("Cards", "HistoryWidget"))
        self.cards_view_btn.setCheckable(True)
        self.cards_view_btn.setChecked(True)
        toggle_layout.addWidget(self.cards_view_btn)

        self.table_view_btn = QToolButton()
        self.table_view_btn.setText(tr("Table", "HistoryWidget"))
        self.table_view_btn.setCheckable(True)
        toggle_layout.addWidget(self.table_view_btn)

        self.grid_view_btn = QToolButton()
        self.grid_view_btn.setText(tr("Library", "HistoryWidget"))
        self.grid_view_btn.setToolTip(tr("Browse downloads as a thumbnail grid", "HistoryWidget"))
        self.grid_view_btn.setCheckable(True)
        toggle_layout.addWidget(self.grid_view_btn)

        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self._view_group.addButton(self.cards_view_btn)
        self._view_group.addButton(self.table_view_btn)
        self._view_group.addButton(self.grid_view_btn)
        self.grid_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_GRID))
        self.cards_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_CARDS))
        self.table_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_TABLE))
        toolbar.addWidget(self.view_toggle)
        layout.addLayout(toolbar)

        # -- One row: search, Filters, actions -------------------------------
        actions_row = ui_kit.FlowLayout(h_spacing=8, v_spacing=6)  # wraps in a narrow window
        self.search_edit = QLineEdit()
        self.search_edit.setAccessibleName(tr("Search history", "HistoryWidget"))
        self.search_edit.setPlaceholderText(tr("Search history...", "HistoryWidget"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(240)
        # Restart the debounce window on every keystroke; only the last one in a burst rebuilds the list.
        self.search_edit.textChanged.connect(lambda _text: self._search_timer.start(HISTORY_SEARCH_DEBOUNCE_MS))
        actions_row.addWidget(self.search_edit)

        self.filters_btn = ui_kit.IconPushButton(tr("Filters", "HistoryWidget"), "sliders-horizontal", None, 16)
        self.filters_btn.setToolTip(tr("Status, website, type, date, length, tag, favourites", "HistoryWidget"))
        self.filters_btn.clicked.connect(self._show_filters_popover)
        actions_row.addWidget(self.filters_btn)

        self.download_again_btn = QPushButton(tr("Download again", "HistoryWidget"))
        self.download_again_btn.setToolTip(tr("Download the selected entries again", "HistoryWidget"))
        self.download_again_btn.clicked.connect(self._redownload_selected)
        self.download_again_btn.setEnabled(False)  # nothing selected yet
        actions_row.addWidget(self.download_again_btn)

        more_btn, more_menu = ui_kit.more_button(
            tr("More", "HistoryWidget"), tr("More history actions", "HistoryWidget")
        )
        more_menu.addAction(tr("Copy URL", "HistoryWidget"), self._copy_selected_url)
        more_menu.addAction(tr("Export CSV", "HistoryWidget"), self._export_csv)
        more_menu.addAction(tr("Export JSON...", "HistoryWidget"), self._export_json)
        more_menu.addAction(tr("Export HTML report...", "HistoryWidget"), self._export_html)
        more_menu.addAction(tr("Import history...", "HistoryWidget"), self._import_history)
        more_menu.addSeparator()
        more_menu.addAction(tr("Storage and clean-up...", "HistoryWidget"), self._show_storage)
        more_menu.addAction(tr("Check a folder for damaged files...", "HistoryWidget"), self._check_folder)
        more_menu.addSeparator()
        more_menu.addAction(tr("Verify files", "HistoryWidget"), self._verify_files)
        more_menu.addAction(tr("Re-verify selected", "HistoryWidget"), self._reverify_selected)
        more_menu.addAction(tr("Verification history...", "HistoryWidget"), self._show_verification_history)
        more_menu.addAction(tr("Export verification report...", "HistoryWidget"), self._export_verification_report)
        more_menu.addAction(tr("Refresh", "HistoryWidget"), self._refresh)
        more_menu.addSeparator()
        more_menu.addAction(tr("Clear history", "HistoryWidget"), self._clear_history)
        actions_row.addWidget(more_btn)
        layout.addLayout(actions_row)

        # Active filters as removable chips under the search; hidden when no filter is set.
        self.filter_chip_row = QWidget()
        self._chip_layout = ui_kit.FlowLayout(self.filter_chip_row, h_spacing=6, v_spacing=4)
        self._chip_layout.setContentsMargins(0, 0, 0, 0)
        self.filter_chip_row.setVisible(False)
        layout.addWidget(self.filter_chip_row)

        # -- Filters popover: every filter, two clicks from the page ---------
        self.filters_popover = QFrame(self, Qt.Popup)
        self.filters_popover.setObjectName("historyFiltersPopover")
        pop = QGridLayout(self.filters_popover)
        pop.setContentsMargins(14, 12, 14, 12)
        pop.setHorizontalSpacing(10)
        pop.setVerticalSpacing(8)
        self.status_filter = QComboBox()
        self.status_filter.setAccessibleName(tr("Status", "HistoryWidget"))
        self.status_filter.addItem(tr("All", "HistoryWidget"), None)
        self.status_filter.addItem(tr("Completed", "HistoryWidget"), "Completed")
        self.status_filter.addItem(tr("Failed", "HistoryWidget"), "Failed")
        self.status_filter.addItem(tr("Canceled", "HistoryWidget"), "Canceled")
        self.status_filter.currentIndexChanged.connect(self._refresh)

        self.site_filter = QComboBox()
        self.site_filter.setAccessibleName(tr("Site", "HistoryWidget"))
        self.site_filter.setMinimumWidth(130)
        self.site_filter.addItem(tr("All", "HistoryWidget"), None)
        self.site_filter.currentIndexChanged.connect(self._refresh)
        self.kind_filter = QComboBox()
        self.kind_filter.setAccessibleName(tr("Type", "HistoryWidget"))
        self.kind_filter.addItem(tr("Any type", "HistoryWidget"), None)
        self.kind_filter.addItem(tr("Video", "HistoryWidget"), "video")
        self.kind_filter.addItem(tr("Audio", "HistoryWidget"), "audio")
        self.kind_filter.addItem(tr("Other", "HistoryWidget"), "other")
        self.date_filter = QComboBox()
        self.date_filter.setAccessibleName(tr("Date", "HistoryWidget"))
        self.date_filter.addItem(tr("Any date", "HistoryWidget"), 0)
        for label, days in (
            (tr("Today", "HistoryWidget"), 1),
            (tr("Last 7 days", "HistoryWidget"), 7),
            (tr("Last 30 days", "HistoryWidget"), 30),
            (tr("Last year", "HistoryWidget"), 365),
        ):
            self.date_filter.addItem(label, days)
        self.length_filter = QComboBox()
        self.length_filter.setAccessibleName(tr("Length", "HistoryWidget"))
        self.length_filter.addItem(tr("Any length", "HistoryWidget"), None)
        self.length_filter.addItem(tr("Under 10 min", "HistoryWidget"), "short")
        self.length_filter.addItem(tr("10 to 60 min", "HistoryWidget"), "medium")
        self.length_filter.addItem(tr("Over 1 hour", "HistoryWidget"), "long")
        self.length_filter.setToolTip(tr("Length is filled in as the library scans your files.", "HistoryWidget"))
        self.tag_filter = QComboBox()
        self.tag_filter.setAccessibleName(tr("Tag", "HistoryWidget"))
        self.tag_filter.setMinimumWidth(110)
        self.tag_filter.addItem(tr("Any tag", "HistoryWidget"), None)
        self.favorites_btn = QToolButton()
        self.favorites_btn.setText(tr("Favourites", "HistoryWidget"))
        self.favorites_btn.setIcon(ui_kit.themed_icon("star", "fg", 16))
        self.favorites_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.favorites_btn.setCheckable(True)
        self.watch_later_btn = QToolButton()
        self.watch_later_btn.setText(tr("Watch later", "HistoryWidget"))
        self.watch_later_btn.setIcon(ui_kit.themed_icon("bookmark", "fg", 16))
        self.watch_later_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.watch_later_btn.setCheckable(True)
        for widget in (self.kind_filter, self.date_filter, self.length_filter, self.tag_filter):
            widget.currentIndexChanged.connect(self._refresh)
        for button in (self.favorites_btn, self.watch_later_btn):
            button.toggled.connect(lambda _c: self._refresh())
        self.saved_btn = QToolButton()
        self.saved_btn.setText(tr("Saved searches", "HistoryWidget"))
        self.saved_btn.setPopupMode(QToolButton.InstantPopup)
        self.saved_btn.setAccessibleName(tr("Saved searches", "HistoryWidget"))
        self.saved_menu = QMenu(self.saved_btn)
        self.saved_menu.aboutToShow.connect(self._fill_saved_menu)
        self.saved_btn.setMenu(self.saved_menu)
        self._saved_path = None  # tests point this at a temporary file
        for row, (text, widget) in enumerate(
            (
                (tr("Status", "HistoryWidget"), self.status_filter),
                (tr("Website", "HistoryWidget"), self.site_filter),
                (tr("Type", "HistoryWidget"), self.kind_filter),
                (tr("Date", "HistoryWidget"), self.date_filter),
                (tr("Length", "HistoryWidget"), self.length_filter),
                (tr("Tag", "HistoryWidget"), self.tag_filter),
            )
        ):
            label = QLabel(text)
            label.setBuddy(widget)
            pop.addWidget(label, row, 0)
            pop.addWidget(widget, row, 1, 1, 2)
        pop.addWidget(self.favorites_btn, 6, 1)
        pop.addWidget(self.watch_later_btn, 6, 2)
        pop.addWidget(self.saved_btn, 7, 1, 1, 2)
        clear_all = QPushButton(tr("Clear filters", "HistoryWidget"))
        clear_all.clicked.connect(self._clear_filters)
        pop.addWidget(clear_all, 8, 1, 1, 2)

        # -- Content stack: empty / cards / tree -------------------------
        self.content_stack = QStackedWidget()

        self.empty_state = ui_kit.EmptyState(
            "history",
            tr("No downloads yet", "HistoryWidget"),
            tr("Completed and failed downloads will appear here.", "HistoryWidget"),
            tr("Clear filters", "HistoryWidget"),
            self._clear_filters,
        )
        self.empty_state.action_button.setVisible(False)
        self.empty_title = self.empty_state.title_label
        self.empty_description = self.empty_state.hint_label
        self.clear_filters_button = self.empty_state.action_button

        self.cards_scroll = QScrollArea()
        self.cards_scroll.setObjectName("historyCardsScroll")
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setFrameShape(QScrollArea.NoFrame)
        self._cards_host = QWidget()
        self.cards_scroll.setWidget(self._cards_host)
        self._cards_layout = QVBoxLayout(self._cards_host)
        self._cards_layout.setContentsMargins(2, 2, 2, 2)
        self._cards_layout.setSpacing(8)
        self._cards_layout.addStretch(1)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(8)
        # L13b: header labels must go through tr() so a language change
        # after startup (or a loaded .qm translator) updates them.
        # Hardcoded English was frozen at widget-build time and never
        # re-translated.
        self.tree.setHeaderLabels(
            [
                tr("Title", "HistoryWidget"),
                tr("Website", "HistoryWidget"),
                tr("Date/Time", "HistoryWidget"),
                tr("Size", "HistoryWidget"),
                tr("Format", "HistoryWidget"),
                tr("Status", "HistoryWidget"),
                tr("Verified", "HistoryWidget"),
                tr("Location", "HistoryWidget"),
            ]
        )
        self.tree.setColumnWidth(0, 220)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection_changed)

        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setWrapping(True)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.setIconSize(self.GRID_ICON)
        self.grid.setGridSize(QSize(self.GRID_ICON.width() + 24, self.GRID_ICON.height() + 64))
        self.grid.setSpacing(6)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._show_grid_menu)
        self.grid.itemDoubleClicked.connect(self._on_grid_double_click)
        self.grid.itemSelectionChanged.connect(self._on_grid_selection_changed)
        self._thumb_pending: list = []
        self._thumb_active = 0
        self._thumb_requested: set = set()
        self._placeholder_icon = None

        self.content_stack.addWidget(self.empty_state)
        self.content_stack.addWidget(self.cards_scroll)
        self.content_stack.addWidget(self.tree)
        self.content_stack.addWidget(self.grid)
        layout.addWidget(self.content_stack, 1)

        # Debounce the search field. Every keystroke used to fire
        # _refresh, which destroys and recreates every HistoryCard
        # (up to 1000 of them) and rebuilds the whole tree - visibly
        # laggy at any history size where you'd bother typing a search
        # in the first place. The status and site dropdowns don't need
        # this: they change on a discrete click, not per keystroke.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._refresh)

        # L17: debounce persistence. add_entry used to write the whole
        # history file (atomic write = 2 fsyncs) on every completion.
        # A 20-item burst meant 40 fsyncs in quick succession, and a
        # "paste and go" playlist finishing all at once froze the UI
        # for a second or more. A 500 ms coalesce window brings a
        # 300-video playlist down to one write at the end of the
        # burst. The window is short enough that a normal single
        # completion still hits disk before the user can react.
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._flush_save)

    # ------------------------------------------------------------------
    # View switching
    # ------------------------------------------------------------------

    def _switch_view(self, mode: str) -> None:
        if mode == self._view_mode:
            return
        self._view_mode = mode
        self.cards_view_btn.setChecked(mode == self.VIEW_CARDS)
        self.table_view_btn.setChecked(mode == self.VIEW_TABLE)
        self.grid_view_btn.setChecked(mode == self.VIEW_GRID)
        if mode == self.VIEW_GRID:
            self._populate_grid(self._visible_rows())
        elif mode == self.VIEW_CARDS:
            # Copy any tree selection across so the same entry stays
            # highlighted after switching.
            selected = self._selected_entries()
            if selected and self._selected_entry_id is None:
                self._set_selected_entry(selected[0].get("id"))
        else:
            if self._tree_stale:
                self._populate_tree(self._visible_rows())
            # Sync tree selection from card selection.
            if self._selected_entry_id:
                for i in range(self.tree.topLevelItemCount()):
                    item = self.tree.topLevelItem(i)
                    if item.data(0, Qt.UserRole) == self._selected_entry_id:
                        self.tree.setCurrentItem(item)
                        break
        self._refresh_content_state()

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    def add_entry(self, entry_partial: dict) -> None:
        entry = dict(entry_partial)
        entry["id"] = uuid.uuid4().hex[:12]
        entry["date"] = time.strftime("%Y-%m-%d %H:%M")
        from core.processing.media import seed_verification_history

        seed_verification_history(entry)
        self.history.append(entry)
        # L17: coalesce the save. _refresh stays synchronous so the
        # new card appears immediately; only the disk write is
        # deferred. main.closeEvent calls flush_pending_save() so a
        # clean shutdown always persists the last burst.
        self._save_timer.start()
        self._refresh()

    def _flush_save(self) -> None:
        """L17: actually write the history file. Called from the
        debounce timer and from flush_pending_save()."""
        if not save_history(self.history):
            QMessageBox.warning(
                self,
                tr("Save History", "HistoryWidget"),
                tr(
                    "Could not save the download history to disk "
                    "(disk full, permissions, or similar). Recent "
                    "entries may not survive the next launch.",
                    "HistoryWidget",
                ),
            )

    def flush_pending_save(self) -> None:
        """L17: force a save if a debounced one is still pending. Called
        from main.closeEvent so a clean shutdown always persists the
        last burst; the atomic write the debounce uses means a crash
        just leaves the previous version intact."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._flush_save()

    def save_now(self) -> None:
        """Item 44: force an immediate save and a UI refresh.

        Used by the StorageCleanupDialog after it mutates history
        entries in place (deleting files, clearing file_path) so the
        change is persisted now and the "Verified" chip / tree row
        update to reflect the deleted file, without waiting for the
        500ms debounce and without needing the widget to know who
        touched its list."""
        self._save_timer.stop()
        self._flush_save()
        self._refresh()

    def url_in_history(self, url: str) -> bool:
        from core.utils import normalize_url

        normalized = normalize_url(url)
        return any(normalize_url(h.get("url", "")) == normalized for h in self.history if h.get("url"))

    def _visible_rows(self) -> list[dict]:
        return library.filter_entries(
            self.history,
            query=self.search_edit.text(),
            status=self.status_filter.currentData(),
            site=self.site_filter.currentData(),
            kind=self.kind_filter.currentData(),
            days=self.date_filter.currentData() or 0,
            length=self.length_filter.currentData(),
            tag=self.tag_filter.currentData(),
            favorites_only=self.favorites_btn.isChecked(),
            watch_later_only=self.watch_later_btn.isChecked(),
        )

    def _refresh(self) -> None:
        # Rebuild the site filter without dropping the user's choice.
        sites = sorted({str(e.get("website") or "Unknown") for e in self.history})
        current_site = self.site_filter.currentData()
        self.site_filter.blockSignals(True)
        self.site_filter.clear()
        self.site_filter.addItem(tr("All", "HistoryWidget"), None)
        for site in sites:
            self.site_filter.addItem(site, site)
        restore_index = self.site_filter.findData(current_site)
        self.site_filter.setCurrentIndex(restore_index if restore_index >= 0 else 0)
        self.site_filter.blockSignals(False)

        current_tag = self.tag_filter.currentData()
        self.tag_filter.blockSignals(True)
        self.tag_filter.clear()
        self.tag_filter.addItem(tr("Any tag", "HistoryWidget"), None)
        for tag, count in library.all_tags(self.history):
            self.tag_filter.addItem(f"{tag} ({count})", tag)
        tag_index = self.tag_filter.findData(current_tag)
        self.tag_filter.setCurrentIndex(tag_index if tag_index >= 0 else 0)
        self.tag_filter.blockSignals(False)

        # Compute the filtered list once and hand it to every consumer.
        # The old code recomputed it inside _refresh_content_state,
        # which - combined with the search box firing _refresh on
        # every keystroke - meant three full filter passes over the
        # history per keystroke. One pass per refresh is enough; the
        # list can't change between the calls in the same method.
        rows = self._visible_rows()
        self._card_limit = self.CARD_PAGE  # a new filter or search starts at the first page
        self._tree_stale = True
        if self._view_mode == self.VIEW_TABLE:  # the table is built only when it is shown
            self._populate_tree(rows)
        self._rebuild_cards(rows)
        if self._view_mode == self.VIEW_GRID:
            self._populate_grid(rows)
        self._refresh_content_state(rows)

        total = len(self.history)
        shown = len(rows)
        self.count_label.setText(
            tr("{count} items", "HistoryWidget").format(count=total)
            if shown == total
            else tr("{shown} of {total}", "HistoryWidget").format(shown=shown, total=total)
        )
        self._refresh_filter_chips()
        self._update_selection_actions()

    def _refresh_content_state(self, rows: list[dict] | None = None) -> None:
        """Switch the content stack between empty / cards / tree.

        `rows` is an optional pre-filtered result from _refresh; when
        omitted (the _switch_view call path, which doesn't have a
        freshly-computed list), it's recomputed here. Making the
        parameter optional rather than required keeps that other
        caller working unchanged."""
        if rows is None:
            rows = self._visible_rows()
        has_rows = bool(rows)
        if has_rows:
            if self._view_mode == self.VIEW_CARDS:
                self.content_stack.setCurrentWidget(self.cards_scroll)
            elif self._view_mode == self.VIEW_GRID:
                self.content_stack.setCurrentWidget(self.grid)
            else:
                self.content_stack.setCurrentWidget(self.tree)
            return
        # Empty (either nothing at all, or a filter that hides everything).
        self.content_stack.setCurrentWidget(self.empty_state)
        if self.history:
            self.empty_title.setText(tr("No matching downloads", "HistoryWidget"))
            self.empty_description.setText(tr("Try changing your search or filters.", "HistoryWidget"))
            self.clear_filters_button.setVisible(True)
        else:
            self.empty_title.setText(tr("No downloads yet", "HistoryWidget"))
            self.empty_description.setText(tr("Completed and failed downloads will appear here.", "HistoryWidget"))
            self.clear_filters_button.setVisible(False)

    def _populate_tree(self, rows: list[dict]) -> None:
        self._tree_stale = False
        self.tree.clear()
        palette = ui_kit.palette()
        for entry in rows:
            status = entry.get("status", "")
            status_text = _entry_status_display(entry)
            if status == "Completed":
                status_text = "\u2713 " + status_text
                status_color = palette["success"]
            elif status == "Failed":
                status_text = "\u26a0 " + status_text
                status_color = palette["danger"]
            elif status == "Canceled":
                status_text = "\u2715 " + status_text
                status_color = palette["warning"]
            else:
                status_color = palette["muted"]
            verified_text, verified_color = _verification_display(
                entry,
                entry.get("id") in self._reverifying_ids,
            )
            from core.utils import format_date_localized

            item = QTreeWidgetItem(
                [
                    str(entry.get("title", "Unknown"))[:50],
                    str(entry.get("website") or "Unknown"),
                    format_date_localized(entry.get("date", "")),
                    str(entry.get("size") or "Unknown"),
                    str(entry.get("format") or "Unknown"),
                    status_text,
                    verified_text,
                    str(entry.get("folder") or "Unknown")[:40],
                ]
            )
            item.setSizeHint(0, QSize(0, 40))
            item.setForeground(5, QColor(status_color))
            font = item.font(5)
            font.setWeight(QFont.DemiBold)
            item.setFont(5, font)
            item.setToolTip(0, str(entry.get("url") or ""))
            item.setForeground(6, QColor(verified_color))
            verified_tip = entry.get("verification_error") or entry.get("file_sha256") or ""
            if entry.get("verification_checked_at"):
                verified_tip = tr("Last checked {when}", "HistoryWidget").format(
                    when=entry["verification_checked_at"]
                ) + ("\n" + verified_tip if verified_tip else "")
            item.setToolTip(6, verified_tip)
            item.setToolTip(7, str(entry.get("folder") or ""))
            item.setData(0, Qt.UserRole, entry.get("id", ""))
            self.tree.addTopLevelItem(item)

    def _rebuild_cards(self, rows: list[dict]) -> None:
        # Remove existing cards.
        for card in list(self._cards.values()):
            self._cards_layout.removeWidget(card)
            card.deleteLater()
        self._cards.clear()
        more = getattr(self, "_more_cards_btn", None)
        if more is not None:
            self._cards_layout.removeWidget(more)
            more.deleteLater()
            self._more_cards_btn = None

        # Build cards a page at a time: a card is a real widget (about a millisecond each), so 2,000
        # of them made every search keystroke take seconds. "Show more" adds the next page.
        self._card_rows = rows
        shown_rows = rows[: self._card_limit]
        for entry in shown_rows:
            entry_id = entry.get("id", "")
            card = HistoryCard(entry_id)
            card.update_from_entry(entry)
            card.clicked.connect(self._on_card_clicked)
            card.double_clicked.connect(self._on_card_double_clicked)
            card.redownload_clicked.connect(self._on_card_redownload)
            card.menu_requested.connect(self._on_card_menu_requested)
            card.action_clicked.connect(self._on_card_action)
            if entry_id == self._selected_entry_id:
                card.set_selected(True)
            self._cards[entry_id] = card
            self._cards_layout.insertWidget(self._cards_layout.count() - 1, card)
        if len(rows) > len(shown_rows):
            left = len(rows) - len(shown_rows)
            self._more_cards_btn = QPushButton(tr("Show {n} more", "HistoryWidget").format(n=min(left, self.CARD_PAGE)))
            self._more_cards_btn.setToolTip(tr("{n} entries are not shown yet", "HistoryWidget").format(n=left))
            self._more_cards_btn.clicked.connect(self._show_more_cards)
            self._cards_layout.insertWidget(self._cards_layout.count() - 1, self._more_cards_btn)

    def _show_more_cards(self) -> None:
        self._card_limit += self.CARD_PAGE
        self._rebuild_cards(self._card_rows)

    def current_search(self, name: str = "") -> dict:
        return {
            "name": name,
            "query": self.search_edit.text(),
            "status": self.status_filter.currentData(),
            "site": self.site_filter.currentData(),
            "kind": self.kind_filter.currentData(),
            "days": self.date_filter.currentData() or 0,
            "length": self.length_filter.currentData(),
            "tag": self.tag_filter.currentData(),
            "favorites": self.favorites_btn.isChecked(),
            "watch_later": self.watch_later_btn.isChecked(),
        }

    def apply_search(self, search: dict) -> None:
        """Set every History filter from a saved search (a site or tag that no longer exists is ignored)."""
        self.search_edit.blockSignals(True)
        self.search_edit.setText(str(search.get("query") or ""))
        self.search_edit.blockSignals(False)
        wanted = {
            self.status_filter: search.get("status") or None,
            self.site_filter: search.get("site") or None,
            self.kind_filter: search.get("kind") or None,
            self.date_filter: int(search.get("days") or 0),
            self.length_filter: search.get("length") or None,
            self.tag_filter: search.get("tag") or None,
        }
        for combo, value in wanted.items():
            combo.blockSignals(True)
            index = combo.findData(value)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)
        for button, key in ((self.favorites_btn, "favorites"), (self.watch_later_btn, "watch_later")):
            button.blockSignals(True)
            button.setChecked(bool(search.get(key)))
            button.blockSignals(False)
        self._refresh()

    def _fill_saved_menu(self) -> None:
        menu = self.saved_menu
        menu.clear()
        menu.addAction(tr("Save the current filters...", "HistoryWidget"), self._save_current_search)
        searches = library.load_saved_searches(self._saved_path)
        if searches:
            menu.addSeparator()
            for search in searches:
                menu.addAction(search["name"], lambda _=False, s=search: self.apply_search(s))
            remove = menu.addMenu(tr("Delete a saved search", "HistoryWidget"))
            for search in searches:
                remove.addAction(search["name"], lambda _=False, n=search["name"]: self._delete_saved_search(n))

    def _save_current_search(self, name: str | None = None) -> None:
        if not name:
            name, accepted = QInputDialog.getText(
                self, tr("Save search", "HistoryWidget"), tr("Name for these filters:", "HistoryWidget")
            )
            if not accepted:
                return
        if not str(name).strip():
            return
        library.save_saved_searches(
            library.upsert_saved_search(
                library.load_saved_searches(self._saved_path), self.current_search(str(name).strip())
            ),
            self._saved_path,
        )

    def _delete_saved_search(self, name: str) -> None:
        library.save_saved_searches(
            [s for s in library.load_saved_searches(self._saved_path) if s["name"] != name], self._saved_path
        )

    def _show_filters_popover(self) -> None:
        pop = self.filters_popover
        pop.adjustSize()
        pop.move(self.filters_btn.mapToGlobal(self.filters_btn.rect().bottomLeft()))
        pop.show()

    def active_filters(self) -> list[tuple[str, str, object]]:
        """(key, label, reset) for each filter that is not at its default; drives the chips."""
        found: list[tuple[str, str, object]] = []
        combos = (
            ("status", self.status_filter, "Status"),
            ("site", self.site_filter, "Website"),
            ("kind", self.kind_filter, "Type"),
            ("date", self.date_filter, "Date"),
            ("length", self.length_filter, "Length"),
            ("tag", self.tag_filter, "Tag"),
        )
        for key, combo, name in combos:
            if combo.currentIndex() > 0:
                found.append((key, f"{tr(name, 'HistoryWidget')}: {combo.currentText()}", combo))
        if self.favorites_btn.isChecked():
            found.append(("favorites", tr("Favourites", "HistoryWidget"), self.favorites_btn))
        if self.watch_later_btn.isChecked():
            found.append(("watch", tr("Watch later", "HistoryWidget"), self.watch_later_btn))
        return found

    def _refresh_filter_chips(self) -> None:
        while self._chip_layout.count():
            item = self._chip_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        active = self.active_filters()
        for key, text, control in active:
            chip = ui_kit.IconPushButton(text, "x", "chip", 12)
            chip.setObjectName("historyFilterChip_" + key)
            chip.setAccessibleName(tr("Remove filter", "HistoryWidget") + ": " + text)
            chip.setToolTip(tr("Remove this filter", "HistoryWidget"))
            chip.clicked.connect(lambda _c=False, ctl=control: self._reset_filter(ctl))
            self._chip_layout.addWidget(chip)
        self.filter_chip_row.setVisible(bool(active))
        self.filters_btn.setText(tr("Filters", "HistoryWidget") + (f" ({len(active)})" if active else ""))

    def _reset_filter(self, control) -> None:
        if isinstance(control, QComboBox):
            control.setCurrentIndex(0)
        else:
            control.setChecked(False)

    def _update_selection_actions(self) -> None:
        n = len(self._selected_entries())
        self.download_again_btn.setEnabled(n > 0)
        self.download_again_btn.setText(tr("Download again", "HistoryWidget") + (f" ({n})" if n else ""))

    def _clear_filters(self) -> None:
        self.search_edit.clear()
        self.status_filter.setCurrentIndex(0)
        self.site_filter.setCurrentIndex(0)
        for combo in (self.kind_filter, self.date_filter, self.length_filter, self.tag_filter):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        for button in (self.favorites_btn, self.watch_later_btn):
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
        self._refresh()

    # ------------------------------------------------------------------
    # Selection helpers
    # ------------------------------------------------------------------

    def _entry_for_item(self, item: QTreeWidgetItem) -> dict | None:
        entry_id = item.data(0, Qt.UserRole)
        return next((h for h in self.history if h.get("id") == entry_id), None)

    def _entry_by_id(self, entry_id: str) -> dict | None:
        return next((h for h in self.history if h.get("id") == entry_id), None)

    def _set_selected_entry(self, entry_id: str | None) -> None:
        self._selected_entry_id = entry_id
        for eid, card in self._cards.items():
            card.set_selected(eid == entry_id)
        self._update_selection_actions()

    def _selected_entries(self) -> list[dict]:
        if self._view_mode == self.VIEW_GRID:
            return [e for e in (self._entry_by_id(i.data(Qt.UserRole)) for i in self.grid.selectedItems()) if e]
        if self._view_mode == self.VIEW_CARDS:
            if not self._selected_entry_id:
                return []
            entry = self._entry_by_id(self._selected_entry_id)
            return [entry] if entry else []
        out = []
        for item in self.tree.selectedItems():
            entry = self._entry_for_item(item)
            if entry:
                out.append(entry)
        return out

    def _on_card_clicked(self, entry_id: str) -> None:
        self._set_selected_entry(entry_id)

    def _on_card_double_clicked(self, entry_id: str) -> None:
        entry = self._entry_by_id(entry_id)
        if not entry:
            return
        if entry.get("file_path") and os.path.isfile(entry["file_path"]):
            self._play_entry(entry)
        elif entry.get("folder") and os.path.isdir(entry["folder"]):
            open_folder(entry["folder"])

    def _on_card_redownload(self, entry_id: str) -> None:
        entry = self._entry_by_id(entry_id)
        if entry and entry.get("url"):
            self.redownload_requested.emit([entry["url"]])

    def _on_card_menu_requested(self, entry_id: str, global_pos: QPoint) -> None:
        entry = self._entry_by_id(entry_id)
        if entry is None:
            return
        self._set_selected_entry(entry_id)
        self._build_entry_menu(entry).exec(global_pos)

    def _on_tree_selection_changed(self) -> None:
        # Keep card selection in sync when the tree's selection changes.
        selected = self.tree.selectedItems()
        if selected:
            entry = self._entry_for_item(selected[0])
            if entry:
                self._set_selected_entry(entry.get("id"))
        self._update_selection_actions()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _redownload_selected(self) -> None:
        entries = self._selected_entries()
        urls = [e["url"] for e in entries if e.get("url")]
        if not urls:
            QMessageBox.information(
                self,
                tr("Download Selected", "HistoryWidget"),
                tr("Select one or more history entries first.", "HistoryWidget"),
            )
            return
        self.redownload_requested.emit(urls)

    def _copy_selected_url(self) -> None:
        entries = self._selected_entries()
        if not entries or not entries[0].get("url"):
            QMessageBox.information(
                self, tr("Copy URL", "HistoryWidget"), tr("Select a history entry first.", "HistoryWidget")
            )
            return
        QApplication.clipboard().setText(entries[0]["url"])

    def _export_csv(self) -> None:
        rows = self._visible_rows()
        if not rows:
            QMessageBox.information(
                self, tr("Export history", "HistoryWidget"), tr("There is nothing to export.", "HistoryWidget")
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Export history", "HistoryWidget"), "download_history.csv", "CSV (*.csv)"
        )
        if not path:
            return
        fields = ["date", "title", "website", "size", "format", "status", "folder", "url"]
        try:
            # L15: Excel on Windows defaults to the ANSI code page for
            # CSV unless the file starts with a UTF-8 BOM. Without the
            # BOM, Urdu/Arabic/accented titles come out as mojibake
            # ("Ä€" for "آ"). utf-8-sig writes the 3-byte BOM; Excel
            # (and LibreOffice) then decode the rest as UTF-8. Every
            # other reader (Python csv, pandas) handles the BOM
            # transparently.
            with atomic_open(path, encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                for entry in rows:
                    writer.writerow({k: _csv_safe_cell(entry.get(k, "")) for k in fields})
        except OSError as e:
            QMessageBox.critical(self, tr("Export history", "HistoryWidget"), str(e))

    def _clear_history(self) -> None:
        reply = QMessageBox.question(
            self, tr("Clear History", "HistoryWidget"), tr("Delete all download history?", "HistoryWidget")
        )
        if reply == QMessageBox.Yes:
            removed = self.history
            self.history = []
            if removed:
                self.history_cleared.emit(list(removed))
            if not save_history(self.history):
                QMessageBox.warning(
                    self,
                    tr("Clear History", "HistoryWidget"),
                    tr(
                        "History was cleared in the app, but saving that change to disk failed "
                        "(disk full, permissions, or similar) - it may reappear next launch.",
                        "HistoryWidget",
                    ),
                )
            self._selected_entry_id = None
            self._refresh()

    def relocate_file(self, old_path: str, new_path: str) -> None:
        """A post-download rule moved or converted a finished file: point
        its history entries at the new location. The stored hash described
        the old bytes, so it is cleared rather than left to mismatch."""
        changed = False
        for entry in self.history:
            if entry.get("file_path") != old_path:
                continue
            entry["file_path"] = new_path
            entry["folder"] = os.path.dirname(new_path)
            entry["format"] = (os.path.splitext(new_path)[1].lstrip(".") or entry.get("format", "")).upper()
            try:
                entry["size"] = format_size(os.path.getsize(new_path))
            except OSError:
                pass
            entry["file_sha256"] = None
            entry["verification_status"] = "unavailable"
            entry["verification_error"] = None
            changed = True
        if changed:
            self._save_timer.start()
            self._refresh()

    def restore_history(self, entries: list) -> None:
        """Undo for "Clear history": put ``entries`` back. Entries added
        since the clear are kept (newest first), ids stay unique."""
        existing_ids = {e.get("id") for e in self.history}
        restored = [e for e in entries if e.get("id") not in existing_ids]
        self.history = list(self.history) + restored
        save_history(self.history)
        self._refresh()

    def _verify_files(self) -> None:
        checked = 0
        missing_ids = []
        missing_titles = []
        for entry in self.history:
            if entry.get("status") != "Completed":
                continue
            file_path = entry.get("file_path")
            if not file_path:
                continue
            checked += 1
            if not Path(file_path).exists():
                missing_ids.append(entry.get("id"))
                missing_titles.append(entry.get("title", "Unknown"))
        if not checked:
            QMessageBox.information(
                self,
                tr("Verify files", "HistoryWidget"),
                tr("No completed downloads with a recorded file path to check.", "HistoryWidget"),
            )
            return
        if missing_ids:
            missing = len(missing_ids)
            preview = "\n".join(f"  \u2022 {t}" for t in missing_titles[:10])
            more = f"\n  \u2026 and {missing - 10} more" if missing > 10 else ""

            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setTextFormat(Qt.PlainText)
            box.setWindowTitle(tr("Verify files", "HistoryWidget"))
            box.setText(
                tr("{missing} of {checked} completed files are missing from disk:", "HistoryWidget").format(
                    missing=missing, checked=checked
                )
                + f"\n\n{preview}{more}"
            )
            redownload_btn = box.addButton(tr("Re-download missing", "HistoryWidget"), QMessageBox.AcceptRole)
            remove_btn = box.addButton(tr("Remove missing entries", "HistoryWidget"), QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Ok)
            box.exec()
            clicked = box.clickedButton()
            if clicked is redownload_btn:
                urls = [h["url"] for h in self.history if h.get("id") in set(missing_ids) and h.get("url")]
                self._remove_entries(missing_ids)
                if urls:
                    self.redownload_requested.emit(urls)
            elif clicked is remove_btn:
                self._remove_entries(missing_ids)
        else:
            QMessageBox.information(
                self,
                tr("Verify files", "HistoryWidget"),
                tr("All {checked} completed files are still on disk.", "HistoryWidget").format(checked=checked),
            )

    def _reverify_entries(self, entries: list) -> None:
        """Core reverify flow, callable from _reverify_selected (which
        uses whatever the user selected) and from a card's menu (which
        passes a specific entry)."""
        title = tr("Re-verify selected", "HistoryWidget")
        entries = [e for e in entries if e.get("status") == "Completed"]
        if not entries:
            QMessageBox.information(self, title, tr("Select one or more completed downloads first.", "HistoryWidget"))
            return
        runnable = [e for e in entries if e.get("file_path") and os.path.isfile(e["file_path"])]
        missing = len(entries) - len(runnable)
        if not runnable:
            QMessageBox.warning(self, title, tr("None of the selected files could be found on disk.", "HistoryWidget"))
            return
        if self._reverifying_ids:
            QMessageBox.information(self, title, tr("A verification run is already in progress.", "HistoryWidget"))
            return
        ids = [e["id"] for e in runnable]
        self._reverifying_ids = set(ids)
        self._refresh()
        try:
            run_in_background(
                _reverify_paths,
                [e["file_path"] for e in runnable],
                on_done=lambda results, ids=ids, missing=missing: self._on_reverified(ids, results, missing),
                on_error=lambda message: self._on_reverify_failed(message),
                pool=heavy_pool,
            )
        except Exception as error:  # noqa: BLE001
            # V7: a launch failure must not leave "Verifying..." stuck.
            self._on_reverify_failed(str(error))

    def _reverify_selected(self) -> None:
        self._reverify_entries(self._selected_entries())

    def _on_reverified(self, ids: list, results: list, missing: int) -> None:
        from core.processing.media import apply_verification_result

        counts = {"passed": 0, "failed": 0, "unavailable": 0}
        changed = 0
        by_id = {e.get("id"): e for e in self.history}
        for entry_id, result in zip(ids, results, strict=False):
            entry = by_id.get(entry_id)
            if entry is None:
                continue
            record = apply_verification_result(entry, result)
            counts[record["status"]] = counts.get(record["status"], 0) + 1
            changed += 1 if record["changed"] else 0
        self._reverifying_ids = set()
        if not save_history(self.history):
            QMessageBox.warning(
                self,
                tr("Re-verify selected", "HistoryWidget"),
                tr("Results were updated in the app but could not be saved to disk.", "HistoryWidget"),
            )
        self._refresh()
        lines = [tr("{passed} passed, {failed} failed, {unavailable} could not run.", "HistoryWidget").format(**counts)]
        if changed:
            lines.append(
                tr("{count} file(s) changed since their previous check.", "HistoryWidget").format(count=changed)
            )
        if missing:
            lines.append(
                tr("{count} selected file(s) were missing from disk and skipped.", "HistoryWidget").format(
                    count=missing
                )
            )
        box = QMessageBox.Warning if counts["failed"] or changed else QMessageBox.Information
        QMessageBox(box, tr("Re-verify selected", "HistoryWidget"), "\n".join(lines), QMessageBox.Ok, self).exec()

    def _on_reverify_failed(self, message: str) -> None:
        self._reverifying_ids = set()
        self._refresh()
        QMessageBox.critical(self, tr("Re-verify selected", "HistoryWidget"), message)

    def _show_verification_history(self) -> None:
        entries = self._selected_entries()
        if not entries:
            QMessageBox.information(
                self,
                tr("Verification history", "HistoryWidget"),
                tr("Select a history entry first.", "HistoryWidget"),
            )
            return
        VerificationHistoryDialog(entries[0], self).exec()

    def _export_verification_report(self) -> None:
        from core.processing.media import export_verification_report

        title = tr("Export verification report", "HistoryWidget")
        entries = self._selected_entries() or self._visible_rows()
        entries = [e for e in entries if e.get("status") == "Completed"]
        if not entries:
            QMessageBox.information(self, title, tr("There are no completed downloads to report on.", "HistoryWidget"))
            return
        path, chosen_filter = QFileDialog.getSaveFileName(
            self,
            title,
            "verification_report.csv",
            "CSV (*.csv);;JSON (*.json);;Text (*.txt)",
        )
        if not path:
            return
        if not Path(path).suffix:
            path += ".json" if "json" in chosen_filter.lower() else ".txt" if "txt" in chosen_filter.lower() else ".csv"
        try:
            export_verification_report(entries, path)
        except OSError as e:
            QMessageBox.critical(self, title, str(e))
            return
        QMessageBox.information(
            self,
            title,
            tr("Saved a report for {count} file(s) to {path}.", "HistoryWidget").format(count=len(entries), path=path),
        )

    def _remove_entries(self, entry_ids: list) -> None:
        ids = set(entry_ids)
        if not ids:
            return
        self.history = [h for h in self.history if h.get("id") not in ids]
        if not save_history(self.history):
            QMessageBox.warning(
                self,
                tr("Remove from History", "HistoryWidget"),
                tr(
                    "The entries were removed in the app, but saving that change to disk "
                    "failed (disk full, permissions, or similar) - they may reappear next launch.",
                    "HistoryWidget",
                ),
            )
        if self._selected_entry_id in ids:
            self._selected_entry_id = None
        self._refresh()

    # ------------------------------------------------------------------
    # Menus
    # ------------------------------------------------------------------

    def _build_entry_menu(self, entry: HistoryEntry) -> QMenu:
        menu = QMenu(self)
        file_path = entry.get("file_path")
        folder = entry.get("folder")

        if file_path and os.path.isfile(file_path):
            # One name for every kind of file, matching the finished-download notification.
            _ext = Path(file_path).suffix.lower()
            _is_media = _ext in _VIDEO_EXTS or _ext in _AUDIO_EXTS
            menu.addAction(tr("Open file", "HistoryWidget"), lambda e=entry: self._play_entry(e))
            if _is_media and library_dialogs.preview_available():
                menu.addAction(tr("Preview here", "HistoryWidget"), lambda e=entry: self._preview_entry(e))
        if file_path and os.path.isfile(file_path):
            menu.addAction(tr("Show in folder", "HistoryWidget"), lambda p=file_path: reveal_file(p))
        elif folder and os.path.isdir(folder):
            menu.addAction(tr("Show in folder", "HistoryWidget"), lambda p=folder: open_folder(p))
        if file_path:
            menu.addAction(
                tr("Copy File Path", "HistoryWidget"), lambda p=file_path: QApplication.clipboard().setText(p)
            )
        menu.addAction(
            tr("Copy URL", "HistoryWidget"),
            lambda u=entry.get("url", ""): QApplication.clipboard().setText(u),  # noqa: B008 (bound now, on purpose)
        )

        menu.addSeparator()
        menu.addAction(
            tr("Remove from favourites", "HistoryWidget")
            if library.is_favorite(entry)
            else tr("Add to favourites", "HistoryWidget"),
            lambda e=entry: self._toggle_flag(e, "favorite"),
        )
        menu.addAction(
            tr("Remove from Watch later", "HistoryWidget")
            if library.is_watch_later(entry)
            else tr("Add to Watch later", "HistoryWidget"),
            lambda e=entry: self._toggle_flag(e, "watch_later"),
        )
        menu.addAction(tr("Edit tags...", "HistoryWidget"), lambda e=entry: self._edit_tags(e))

        if entry.get("url"):
            menu.addSeparator()
            menu.addAction(
                tr("Use Previous Settings", "HistoryWidget"),
                lambda e=dict(entry): self.history_action_requested.emit("use_settings", e),
            )
            if entry.get("download_options"):
                menu.addAction(
                    tr("Clone Previous Download", "HistoryWidget"),
                    lambda e=dict(entry): self.history_action_requested.emit("clone", e),
                )
                menu.addAction(
                    tr("Re-download Previous Download", "HistoryWidget"),
                    lambda e=dict(entry): self.history_action_requested.emit("redownload_previous", e),
                )
            menu.addAction(
                tr("Re-download with Current Settings", "HistoryWidget"),
                lambda e=dict(entry): self.history_action_requested.emit("redownload_current", e),
            )

        if entry.get("status") == "Completed" and entry.get("file_path"):
            menu.addSeparator()
            menu.addAction(
                tr("Convert or edit video...", "HistoryWidget"),
                lambda e=dict(entry): self.history_action_requested.emit("process_video", e),
            )
            menu.addAction(
                tr("Convert or edit audio...", "HistoryWidget"),
                lambda e=dict(entry): self.history_action_requested.emit("process_audio", e),
            )

        if entry.get("status") == "Completed":
            menu.addSeparator()
            menu.addAction(
                tr("Re-verify", "HistoryWidget"),
                lambda e=dict(entry): self._reverify_entries([e]),
            )
            menu.addAction(
                tr("Verification history...", "HistoryWidget"),
                lambda e=dict(entry): VerificationHistoryDialog(e, self).exec(),
            )

        menu.addSeparator()
        menu.addAction(
            tr("Remove from History", "HistoryWidget"),
            lambda eid=entry.get("id"): self._remove_entries([eid]),  # noqa: B008 (bound now, on purpose)
        )
        return menu

    # ------------------------------------------------------------------
    # Library: quick actions, tags, grid, storage, integrity, import/export
    # ------------------------------------------------------------------

    def _changed(self, rebuild: bool = True) -> None:
        self._save_timer.start()
        if rebuild:
            self._refresh()

    def _on_card_action(self, entry_id: str, action: str) -> None:
        entry = self._entry_by_id(entry_id)
        if entry is None:
            return
        self._set_selected_entry(entry_id)
        path = entry.get("file_path")
        if action == "favorite":
            self._toggle_flag(entry, "favorite")
        elif action == "play":
            self._play_entry(entry)
        elif action == "folder":
            self._show_in_folder(entry)
        elif action == "copy" and path:
            QApplication.clipboard().setText(path)

    def _toggle_flag(self, entry: HistoryEntry, key: str) -> None:
        if key == "favorite":
            library.set_favorite(entry, not library.is_favorite(entry))
        else:
            library.set_watch_later(entry, not library.is_watch_later(entry))
            if library.is_watch_later(entry):
                library.mark_watched(entry, False)
        self._changed()

    def _edit_tags(self, entry: HistoryEntry) -> None:
        text, ok = QInputDialog.getText(
            self,
            tr("Edit tags", "HistoryWidget"),
            tr("Tags, separated by commas:", "HistoryWidget"),
            text=", ".join(library.entry_tags(entry)),
        )
        if ok:
            library.set_tags(entry, text)
            self._changed()

    def _play_entry(self, entry: HistoryEntry) -> None:
        path = entry.get("file_path")
        if not path or not os.path.isfile(path):
            QMessageBox.information(
                self, tr("Play", "HistoryWidget"), tr("The file is no longer at its saved location.", "HistoryWidget")
            )
            return
        open_file(path)
        # Playing something takes it off the Watch later list.
        if library.is_watch_later(entry):
            library.set_watch_later(entry, False)
            library.mark_watched(entry, True)
            self._changed()
        elif not entry.get("watched"):
            library.mark_watched(entry, True)
            self._save_timer.start()

    def _preview_entry(self, entry: HistoryEntry) -> None:
        path = entry.get("file_path")
        if not path or not os.path.isfile(path):
            return
        try:
            dialog = library_dialogs.PreviewDialog(path, str(entry.get("title") or ""), self)
        except Exception:  # noqa: BLE001 - no multimedia backend: use the system player
            self._play_entry(entry)
            return
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        dialog.show()
        dialog.player.play()

    def _show_in_folder(self, entry: HistoryEntry) -> None:
        path = entry.get("file_path")
        folder = str(Path(path).parent) if path else entry.get("folder")
        if folder and os.path.isdir(folder):
            open_folder(folder)

    # ---- grid ("Library" view)
    def _grid_placeholder(self) -> QIcon:
        if self._placeholder_icon is None:
            pixmap = QPixmap(self.GRID_ICON)
            pixmap.fill(QColor(ui_kit.palette().get("surface", "#3a3a3a")))
            self._placeholder_icon = QIcon(pixmap)
        return self._placeholder_icon

    def _populate_grid(self, rows: list[dict]) -> None:
        self.grid.clear()
        selected = self._selected_entry_id
        for entry in rows:
            flags = ("\u2605 " if library.is_favorite(entry) else "") + (
                "\u2691 " if library.is_watch_later(entry) else ""
            )
            item = QListWidgetItem(self._grid_placeholder(), flags + str(entry.get("title") or "Unknown")[:60])
            item.setData(Qt.UserRole, entry.get("id", ""))
            item.setToolTip(
                "\n".join(
                    x
                    for x in (
                        str(entry.get("title") or ""),
                        str(entry.get("website") or ""),
                        str(entry.get("date") or ""),
                        str(entry.get("size") or ""),
                        " ".join("#" + t for t in library.entry_tags(entry)),
                    )
                    if x
                )
            )
            item.setSizeHint(self.grid.gridSize())
            self.grid.addItem(item)
            if entry.get("id") == selected:
                item.setSelected(True)
            self._queue_thumbnail(entry)
        self._pump_thumbnails()

    def _queue_thumbnail(self, entry: HistoryEntry) -> None:
        path = entry.get("file_path")
        if not path or entry.get("status") != "Completed":
            return
        key = (entry.get("id"), path)
        if key in self._thumb_requested:
            self._apply_cached_thumbnail(entry)
            return
        self._thumb_requested.add(key)
        self._thumb_pending.append(entry)

    def _apply_cached_thumbnail(self, entry: HistoryEntry) -> None:
        dest = library_thumbs.thumb_path_for(entry.get("file_path") or "")
        if dest is not None and dest.is_file():
            self._set_grid_icon(entry.get("id"), str(dest))

    def _pump_thumbnails(self) -> None:
        while self._thumb_active < self.MAX_THUMB_JOBS and self._thumb_pending:
            entry = self._thumb_pending.pop(0)
            path = entry.get("file_path")
            if not path or not os.path.isfile(path):
                continue
            self._thumb_active += 1
            run_in_background(
                library_thumbs.ensure_thumbnail,
                path,
                on_done=lambda result, e=entry: self._on_thumbnail_ready(e, result),
                on_error=lambda _err, e=entry: self._on_thumbnail_ready(e, None),
                pool=heavy_pool,
            )

    def _on_thumbnail_ready(self, entry: HistoryEntry, result: dict | None) -> None:
        self._thumb_active = max(0, self._thumb_active - 1)
        if result:
            changed = False
            try:
                found = float(result.get("duration") or 0)
            except (TypeError, ValueError):
                found = 0.0
            if found > 0 and math.isfinite(found) and not entry.get("duration"):
                entry["duration"] = found
                changed = True
            if result.get("kind") and entry.get("kind") != result["kind"]:
                entry["kind"] = result["kind"]
                changed = True
            if changed:
                self._save_timer.start()
            if result.get("path"):
                self._set_grid_icon(entry.get("id"), result["path"])
        self._pump_thumbnails()

    def _set_grid_icon(self, entry_id: str | None, image_path: str) -> None:
        try:
            for index in range(self.grid.count()):
                item = self.grid.item(index)
                if item.data(Qt.UserRole) == entry_id:
                    pixmap = QPixmap(image_path)
                    if not pixmap.isNull():
                        item.setIcon(QIcon(pixmap.scaled(self.GRID_ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                    return
        except RuntimeError:
            pass  # widget closed while a job was running

    def scan_library_facts(self) -> None:
        """Fill in missing length / type for entries that have a file, so the
        length filter works for older history. Runs a few at a time."""
        for entry in self.history:
            if entry.get("status") == "Completed" and entry.get("file_path") and entry.get("duration") is None:
                self._queue_thumbnail(entry)
        self._pump_thumbnails()

    def _show_grid_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        if item is None:
            return
        entry = self._entry_by_id(item.data(Qt.UserRole))
        if entry:
            self._set_selected_entry(entry.get("id"))
            self._build_entry_menu(entry).exec(self.grid.viewport().mapToGlobal(pos))

    def _on_grid_double_click(self, item) -> None:
        self._on_card_double_clicked(item.data(Qt.UserRole))

    def _on_grid_selection_changed(self) -> None:
        items = self.grid.selectedItems()
        if items:
            self._selected_entry_id = items[0].data(Qt.UserRole)
        self._update_selection_actions()

    # ---- storage dashboard and integrity check
    def _show_storage(self) -> None:
        dialog = library_dialogs.StorageDashboardDialog(self.history, self)
        dialog.files_deleted.connect(self._on_files_deleted)
        dialog.exec()

    def _on_files_deleted(self, paths: list) -> None:
        gone = {os.path.normcase(p) for p in paths}
        for entry in self.history:
            path = entry.get("file_path")
            if path and os.path.normcase(path) in gone:
                entry["file_path"] = None
                entry["verification_status"] = "unavailable"
                entry.pop("file_sha256", None)
        self.save_now()

    def _check_folder(self) -> None:
        folder = ""
        for entry in reversed(self.history):
            if entry.get("folder") and os.path.isdir(entry["folder"]):
                folder = entry["folder"]
                break
        dialog = library_dialogs.FolderIntegrityDialog(folder, self)
        dialog.scan_finished.connect(self._on_folder_scan)
        dialog.exec()

    def _on_folder_scan(self, scan: dict) -> None:
        if library.apply_scan_to_history(self.history, scan):
            self.save_now()

    # ---- export / import
    def _export_json(self) -> None:
        self._export_with(tr("JSON (*.json)", "HistoryWidget"), "download_history.json", library.export_history_json)

    def _export_html(self) -> None:
        self._export_with(tr("HTML (*.html)", "HistoryWidget"), "download_history.html", library.export_history_html)

    def _export_with(self, file_filter: str, default_name: str, writer) -> None:
        rows = self._visible_rows()
        if not rows:
            QMessageBox.information(
                self, tr("Export history", "HistoryWidget"), tr("There is nothing to export.", "HistoryWidget")
            )
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Export history", "HistoryWidget"), default_name, file_filter)
        if not path:
            return
        try:
            count = writer(rows, path)
        except OSError as exc:
            QMessageBox.warning(self, tr("Export history", "HistoryWidget"), str(exc))
            return
        QMessageBox.information(
            self, tr("Export history", "HistoryWidget"), tr("Exported {n} item(s).", "HistoryWidget").format(n=count)
        )

    def _import_history(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Import history", "HistoryWidget"), "", tr("History files (*.json *.csv)", "HistoryWidget")
        )
        if path:
            self.import_history_file(path)

    def import_history_file(self, path: str) -> int:
        try:
            fresh, skipped = library.import_history(path, self.history)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr("Import history", "HistoryWidget"), str(exc))
            return 0
        if fresh:
            self.history = (self.history + fresh)[-library.HISTORY_LIMIT :]
            self._changed()
        QMessageBox.information(
            self,
            tr("Import history", "HistoryWidget"),
            tr("Added {added} item(s); skipped {skipped} already present or invalid.", "HistoryWidget").format(
                added=len(fresh), skipped=skipped
            ),
        )
        return len(fresh)

    def _show_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        entry = self._entry_for_item(item)
        if not entry:
            return
        self._build_entry_menu(entry).exec(self.tree.viewport().mapToGlobal(pos))

    def _on_double_click(self, item: QTreeWidgetItem, _col: int) -> None:
        entry = self._entry_for_item(item)
        if not entry:
            return
        if entry.get("file_path") and os.path.isfile(entry["file_path"]):
            open_file(entry["file_path"])
        elif entry.get("folder") and os.path.isdir(entry["folder"]):
            open_folder(entry["folder"])
