"""Format explorer, playlist download and site search dialogs.

Split out of dialogs_basic.py; everything here is still importable from dialogs_basic."""

import json
import math
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    tr,
)
from core.utils import (
    build_channel_tab_url,
    build_format_explorer_rows,
    format_selector_for_row,
)
from ui.dialogs.dialogs_common import _guarded, _muted, _number_sort_key
from ui.system.tools import run_in_background


class _SortableTableItem(QTableWidgetItem):
    """A QTableWidgetItem that sorts on a caller-supplied key rather
    than on the display string. Needed because "1080p" < "720p"
    lexically but 1080 > 720 numerically - the user expectation for a
    resolution column is numeric sorting."""

    def __init__(self, text: str, sort_key):
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other) -> bool:
        if isinstance(other, _SortableTableItem):
            try:
                return self._sort_key < other._sort_key
            except TypeError:
                # Mixed types in a column (shouldn't happen, but be
                # safe): fall back to string comparison.
                return str(self._sort_key) < str(other._sort_key)
        return super().__lt__(other)


class FormatExplorerDialog(QDialog):
    """Full-detail table of every format yt-dlp reported for a video -
    ID/type/resolution/fps/codec/bitrate/size/HDR/container - with
    filter dropdowns, for the rare case Simple mode's friendly filters
    and Advanced mode's labeled list still aren't precise enough (an
    exact format_id, or a codec/resolution/fps/HDR combination that
    doesn't exist as a single format and needs picking video+audio
    separately). Returns a ready-to-use yt-dlp format-selector string
    via chosen_selector() - the same field video_tab.py's custom
    selector box and Quick Presets already populate, so nothing
    downstream needs to know a format was picked through this dialog
    rather than typed or chosen from a preset.
    """

    # Item 7: split the old combined "Codec" column into Video/Audio
    # and add Channels + Sample rate so a user picking a specific
    # stream can see the audio details without opening LinkInfoDialog.
    _COLUMNS = [
        "ID",
        "Type",
        "Resolution",
        "FPS",
        "Video",
        "Audio",
        "Bitrate",
        "Size",
        "Channels",
        "Sample rate",
        "HDR",
        "Container",
    ]

    def __init__(self, formats: list, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Explore Formats", "Dialogs"))
        self.resize(720, 480)
        self._all_rows = build_format_explorer_rows(formats)
        self._chosen_selector: str | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                tr(
                    "Every format this video reports, straight from yt-dlp. Picking a "
                    "video-only row automatically pairs it with the best available audio.",
                    "Dialogs",
                )
            )
        )

        filter_row = QHBoxLayout()
        self.type_filter = self._make_filter_combo(
            tr("Type", "Dialogs"),
            [
                tr("Any", "Dialogs"),
                tr("Video+Audio", "Dialogs"),
                tr("Video only", "Dialogs"),
                tr("Audio only", "Dialogs"),
            ],
            filter_row,
        )
        self.res_filter = self._make_filter_combo(
            tr("Resolution", "Dialogs"),
            [tr("Any", "Dialogs")]
            + sorted(
                {r["resolution"] for r in self._all_rows if r["resolution"] != "—"}, key=_number_sort_key, reverse=True
            ),
            filter_row,
        )
        self.fps_filter = self._make_filter_combo(
            tr("FPS", "Dialogs"),
            [tr("Any", "Dialogs")]
            + sorted(
                {r["fps_label"] for r in self._all_rows if r["fps_label"] != "—"}, key=_number_sort_key, reverse=True
            ),
            filter_row,
        )
        self.vcodec_filter = self._make_filter_combo(
            tr("Video codec", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["vcodec"] for r in self._all_rows if r["vcodec"] != "—"}),
            filter_row,
        )
        self.acodec_filter = self._make_filter_combo(
            tr("Audio codec", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["acodec"] for r in self._all_rows if r["acodec"] != "—"}),
            filter_row,
        )
        self.hdr_filter = self._make_filter_combo(
            tr("HDR", "Dialogs"),
            [tr("Any", "Dialogs"), tr("HDR only", "Dialogs"), tr("SDR only", "Dialogs")],
            filter_row,
        )
        self.container_filter = self._make_filter_combo(
            tr("Container", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["container"] for r in self._all_rows if r["container"] != "—"}),
            filter_row,
        )
        filter_row.addStretch(1)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(self._COLUMNS))
        self.table.setHorizontalHeaderLabels(
            [
                tr("ID", "Dialogs"),
                tr("Type", "Dialogs"),
                tr("Resolution", "Dialogs"),
                tr("FPS", "Dialogs"),
                tr("Video", "Dialogs"),
                tr("Audio", "Dialogs"),
                tr("Bitrate", "Dialogs"),
                tr("Size", "Dialogs"),
                tr("Channels", "Dialogs"),
                tr("Sample rate", "Dialogs"),
                tr("HDR", "Dialogs"),
                tr("Container", "Dialogs"),
            ]
        )
        # Item 7: sortable columns. _SortableTableItem (defined below)
        # compares on a numeric sort key so "1080p" sorts above "720p"
        # numerically, not lexically.
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._update_use_button_state)
        self.table.itemDoubleClicked.connect(lambda *_: self._use_selected())
        layout.addWidget(self.table, 1)

        self.count_label = _muted("")
        layout.addWidget(self.count_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "Dialogs"))
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(cancel_btn)
        self.use_btn = QPushButton(tr("Use Selected Format", "Dialogs"))
        self.use_btn.setProperty("variant", "accent")
        self.use_btn.setEnabled(False)
        self.use_btn.clicked.connect(self._use_selected)
        buttons.addWidget(self.use_btn)
        layout.addLayout(buttons)

        self._populate_table(self._all_rows)
        self.finished.connect(self.deleteLater)

    def _make_filter_combo(self, label_text: str, values: list, target_layout: QHBoxLayout) -> QComboBox:
        col = QVBoxLayout()
        lbl = QLabel(label_text)
        lbl.setProperty("role", "muted")
        col.addWidget(lbl)
        combo = QComboBox()
        combo.addItems(values)
        combo.currentIndexChanged.connect(self._apply_filters)
        lbl.setBuddy(combo)
        col.addWidget(combo)
        wrapper = QWidget()
        wrapper.setLayout(col)
        target_layout.addWidget(wrapper)
        return combo

    def _apply_filters(self, *_args) -> None:
        any_label = tr("Any", "Dialogs")

        def selected(combo: QComboBox) -> str | None:
            text = combo.currentText()
            return None if text == any_label else text

        type_map = {
            tr("Video+Audio", "Dialogs"): "video_audio",
            tr("Video only", "Dialogs"): "video",
            tr("Audio only", "Dialogs"): "audio",
        }
        wanted_type = type_map.get(self.type_filter.currentText())
        wanted_res = selected(self.res_filter)
        wanted_fps = selected(self.fps_filter)
        wanted_vcodec = selected(self.vcodec_filter)
        wanted_acodec = selected(self.acodec_filter)
        wanted_hdr = self.hdr_filter.currentText()
        wanted_container = selected(self.container_filter)

        def matches(row: dict) -> bool:
            if wanted_type and row["type"] != wanted_type:
                return False
            if wanted_res and row["resolution"] != wanted_res:
                return False
            if wanted_fps and row["fps_label"] != wanted_fps:
                return False
            if wanted_vcodec and row["vcodec"] != wanted_vcodec:
                return False
            if wanted_acodec and row["acodec"] != wanted_acodec:
                return False
            if wanted_hdr == tr("HDR only", "Dialogs") and not row["hdr"]:
                return False
            if wanted_hdr == tr("SDR only", "Dialogs") and row["hdr"]:
                return False
            if wanted_container and row["container"] != wanted_container:
                return False
            return True

        self._populate_table([r for r in self._all_rows if matches(r)])

    def _populate_table(self, rows: list) -> None:
        # Disable sorting during population - Qt re-sorts on every
        # setItem when sorting is on, which is O(n² log n) on a large
        # format list and can reorder rows mid-fill.
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            # Sort keys: prefer numeric where applicable so
            # "1080p" doesn't sort between "100p" and "1440p".
            channels = row.get("channels")
            sample_rate = row.get("sample_rate")
            cells = [
                (row["format_id"], row["format_id"]),
                (self._type_display(row["type"]), row["type"]),
                (row["resolution"], row.get("height") or 0),
                (row["fps_label"], row.get("fps") or 0),
                (row["vcodec"], row["vcodec"]),
                (row["acodec"], row["acodec"]),
                (row["bitrate"], row.get("bitrate_kbps", 0)),
                (row["size"], row.get("size_bytes", 0)),
                (str(channels) if channels else "—", channels or 0),
                (f"{int(sample_rate)} Hz" if sample_rate else "—", sample_rate or 0),
                ((row.get("hdr_label") or tr("Yes", "Dialogs")) if row["hdr"] else "", int(bool(row["hdr"]))),
                (row["container"], row["container"]),
            ]
            for c, (display, sort_key) in enumerate(cells):
                item = _SortableTableItem(display, sort_key)
                item.setData(Qt.UserRole, row)
                self.table.setItem(r, c, item)
        # Re-enable sorting now that the rows are populated. The table
        # will sort by the current sort indicator.
        self.table.setSortingEnabled(True)
        self.count_label.setText(
            tr("{shown} of {total} formats", "Dialogs").format(
                shown=len(rows),
                total=len(self._all_rows),
            )
        )
        self._update_use_button_state()

    @staticmethod
    def _type_display(row_type: str) -> str:
        return {
            "video_audio": tr("Video+Audio", "Dialogs"),
            "video": tr("Video", "Dialogs"),
            "audio": tr("Audio", "Dialogs"),
        }[row_type]

    def _update_use_button_state(self) -> None:
        self.use_btn.setEnabled(bool(self.table.selectedItems()))

    def _use_selected(self) -> None:
        selected = self.table.selectedItems()
        if not selected:
            return
        row = selected[0].data(Qt.UserRole)
        self._chosen_selector = format_selector_for_row(row)
        self.accept()

    def chosen_selector(self) -> str | None:
        return self._chosen_selector


from core.downloads.playlist_selection import (
    playlist_entry_date as _playlist_entry_date,  # noqa: E402,F401  (logic lives in core)
)


def _playlist_entry_duration(entry: dict) -> float | None:
    value = entry.get("duration")
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    return duration if math.isfinite(duration) and duration >= 0 else None


def _playlist_duration_text(seconds: float | None) -> str:
    if seconds is None or not math.isfinite(seconds):
        return tr("Unknown", "Dialogs")
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


from core.downloads.playlist_selection import (
    playlist_entry_failed as _playlist_entry_failed,  # noqa: E402,F401  (logic lives in core)
)


def _playlist_entry_key(entry: dict, index: int) -> str:
    for key in ("id", "url", "webpage_url"):
        value = entry.get(key)
        if value:
            return f"{key}:{value}"
    return f"index:{index}"


class PlaylistDownloadDialog(QDialog):
    """Choose the selected video, a custom subset, a range, or the full playlist."""

    def __init__(
        self,
        title: str,
        total_entries: int,
        selected_title: str = "",
        entries: list | None = None,
        parent: QWidget | None = None,
        is_channel: bool = False,
        url: str = "",
        cookie_opts: dict | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Playlist download", "Dialogs"))
        self.resize(760, 760)
        self.setMinimumSize(620, 600)
        self.total_entries = max(0, total_entries)
        self._entries = list(entries or [])
        self._choice = {"mode": "all", "start": 1, "end": self.total_entries}
        self.playlist_title = title or tr("Playlist", "Dialogs")

        layout = QVBoxLayout(self)
        heading = QLabel(
            tr("{title} ({count} videos)", "Dialogs").format(
                title=title or tr("Playlist", "Dialogs"),
                count=total_entries,
            )
        )
        heading.setProperty("role", "title")
        heading.setTextFormat(Qt.PlainText)  # the title comes from the web
        heading.setWordWrap(True)
        layout.addWidget(heading)

        # Item 4: channel URLs and playlists both come through this
        # dialog (check_link_status reports both as is_playlist=True).
        # Channels are typically huge and date-ordered, so the date
        # filter is the most useful control on this page - call that
        # out explicitly rather than making the user guess.
        # Item 4: state needed for the channel tab feature.
        self._is_channel = is_channel
        self._channel_url = url
        self._cookie_opts = cookie_opts or {}
        self._current_tab = "videos"
        self._previous_tab = "videos"
        self._initial_selected_title = selected_title

        if is_channel:
            channel_hint = QLabel(
                tr(
                    "This is a channel. Use the tabs below to load the "
                    "Videos, Shorts, or Live listings, then pick which "
                    "items to download.",
                    "Dialogs",
                )
            )
            channel_hint.setWordWrap(True)
            channel_hint.setProperty("role", "muted")
            layout.addWidget(channel_hint)

            # Tab buttons: each triggers a fresh flat extract of the
            # corresponding channel listing.
            tab_row = QHBoxLayout()
            self._tab_group = QButtonGroup(self)
            self._tab_group.setExclusive(True)
            self._tab_buttons = {}
            for tab_id, label in (
                ("videos", tr("Videos", "Dialogs")),
                ("shorts", tr("Shorts", "Dialogs")),
                ("streams", tr("Live", "Dialogs")),
            ):
                btn = QPushButton(label)
                btn.setCheckable(True)
                if tab_id == "videos":
                    btn.setChecked(True)
                self._tab_group.addButton(btn)
                self._tab_buttons[tab_id] = btn
                btn.clicked.connect(lambda _c=False, t=tab_id: self._switch_channel_tab(t))
                tab_row.addWidget(btn)
            tab_row.addStretch(1)
            layout.addLayout(tab_row)

        self.choice_group = QButtonGroup(self)
        self.video_radio = QRadioButton(
            tr("Selected video only: {title}", "Dialogs").format(
                title=selected_title or tr("not identified in playlist", "Dialogs"),
            )
        )
        self.video_radio.setEnabled(bool(selected_title))
        self.video_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.video_radio)
        layout.addWidget(self.video_radio)

        self.selected_radio = QRadioButton(tr("Choose specific videos", "Dialogs"))
        self.selected_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.selected_radio)
        layout.addWidget(self.selected_radio)

        self._selected_widget = QWidget()
        selected_layout = QVBoxLayout(self._selected_widget)
        selected_layout.setContentsMargins(0, 0, 0, 0)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(tr("Filter items by title, id, or number...", "Dialogs"))
        self.filter_edit.textChanged.connect(self._apply_filter)
        selected_layout.addWidget(self.filter_edit)
        self.selected_list = QListWidget()
        self.selected_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.selected_list.setAlternatingRowColors(True)
        self.selected_list.setUniformItemSizes(True)
        self.selected_list.itemChanged.connect(self._update_selected_count)
        selected_layout.addWidget(self.selected_list, 1)
        self.selected_count_label = QLabel(tr("0 selected", "Dialogs"))
        selected_layout.addWidget(self.selected_count_label)

        filter_group = QWidget()
        filter_layout = QVBoxLayout(filter_group)
        filter_layout.setContentsMargins(0, 4, 0, 4)
        filter_row = QHBoxLayout()
        self.date_from_edit = QLineEdit()
        self.date_from_edit.setPlaceholderText(tr("From date (YYYYMMDD)", "Dialogs"))
        self.date_to_edit = QLineEdit()
        self.date_to_edit.setPlaceholderText(tr("To date (YYYYMMDD)", "Dialogs"))
        filter_row.addWidget(self.date_from_edit)
        filter_row.addWidget(self.date_to_edit)
        filter_layout.addLayout(filter_row)
        filter_row = QHBoxLayout()
        self.duration_min_edit = QLineEdit()
        self.duration_min_edit.setPlaceholderText(tr("Min duration (seconds)", "Dialogs"))
        self.duration_max_edit = QLineEdit()
        self.duration_max_edit.setPlaceholderText(tr("Max duration (seconds)", "Dialogs"))
        filter_row.addWidget(self.duration_min_edit)
        filter_row.addWidget(self.duration_max_edit)
        filter_layout.addLayout(filter_row)
        filter_row = QHBoxLayout()
        self.index_from_edit = QLineEdit()
        self.index_from_edit.setPlaceholderText(tr("First index", "Dialogs"))
        self.index_to_edit = QLineEdit()
        self.index_to_edit.setPlaceholderText(tr("Last index", "Dialogs"))
        filter_row.addWidget(self.index_from_edit)
        filter_row.addWidget(self.index_to_edit)
        filter_layout.addLayout(filter_row)
        self.select_matching_button = QPushButton(tr("Select matching items", "Dialogs"))
        self.select_matching_button.clicked.connect(self._select_matching_entries)
        filter_layout.addWidget(self.select_matching_button)
        self.select_failed_button = QPushButton(tr("Select failed/unavailable only", "Dialogs"))
        self.select_failed_button.setToolTip(
            tr(
                "Select entries the extractor marks as failed, unavailable, or containing an error.",
                "Dialogs",
            )
        )
        self.select_failed_button.clicked.connect(self._select_failed_entries)
        filter_layout.addWidget(self.select_failed_button)
        selected_layout.addWidget(filter_group)

        self.playlist_stats_label = QLabel()
        self.playlist_stats_label.setProperty("role", "muted")
        self.playlist_stats_label.setWordWrap(True)
        selected_layout.addWidget(self.playlist_stats_label)
        layout.addWidget(self._selected_widget)
        self.selected_radio.toggled.connect(self._set_selected_enabled)
        self._set_selected_enabled(False)

        self.range_radio = QRadioButton(tr("Choose a range of playlist items", "Dialogs"))
        self.range_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.range_radio)
        layout.addWidget(self.range_radio)

        range_row = QHBoxLayout()
        range_row.addWidget(QLabel(tr("From", "Dialogs")))
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, max(1, self.total_entries))
        self.start_spin.setValue(1)
        range_row.addWidget(self.start_spin)
        range_row.addWidget(QLabel(tr("to", "Dialogs")))
        self.end_spin = QSpinBox()
        self.end_spin.setRange(1, max(1, self.total_entries))
        self.end_spin.setValue(max(1, self.total_entries))
        range_row.addWidget(self.end_spin)
        range_row.addStretch(1)
        layout.addLayout(range_row)
        self.range_radio.toggled.connect(self._set_range_enabled)
        self._set_range_enabled(False)

        self.all_radio = QRadioButton(tr("Entire playlist", "Dialogs"))
        self.all_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.all_radio)
        layout.addWidget(self.all_radio)

        naming_row = QHBoxLayout()
        naming_row.addWidget(QLabel(tr("Playlist filename template:", "Dialogs")))
        self.naming_template_edit = QLineEdit()
        self.naming_template_edit.setPlaceholderText(tr("Use default download naming", "Dialogs"))
        self.naming_template_edit.setToolTip(
            tr(
                "Optional yt-dlp filename template for this playlist, e.g. "
                "%(playlist_index)03d - %(title)s.%(ext)s. Keep it to a filename; "
                "folder separators are not allowed.",
                "Dialogs",
            )
        )
        naming_row.addWidget(self.naming_template_edit, 1)
        layout.addLayout(naming_row)

        # Item 2: reverse playlist order. Downloads the last entry
        # first, but keeps each entry's original playlist index for
        # the filename template - useful for channels where new videos
        # appear at the end of the list.
        reverse_row = QHBoxLayout()
        self.reverse_order_check = QCheckBox(
            tr(
                "Reverse order (download the last entry first)",
                "Dialogs",
            )
        )
        self.reverse_order_check.setToolTip(
            tr(
                "Useful for channels where the newest videos appear last. "
                "Filenames still use each entry's original playlist index.",
                "Dialogs",
            )
        )
        reverse_row.addWidget(self.reverse_order_check)
        reverse_row.addStretch(1)
        layout.addLayout(reverse_row)
        config_row = QHBoxLayout()
        self.save_config_button = QPushButton(tr("Save playlist configuration...", "Dialogs"))
        self.save_config_button.clicked.connect(self._save_configuration)
        config_row.addWidget(self.save_config_button)
        self.load_config_button = QPushButton(tr("Load configuration...", "Dialogs"))
        self.load_config_button.clicked.connect(self._load_configuration)
        config_row.addWidget(self.load_config_button)
        config_row.addStretch(1)
        layout.addLayout(config_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("Cancel", "Dialogs"))
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.continue_button = QPushButton(tr("Continue", "Dialogs"))
        self.continue_button.setProperty("variant", "accent")
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self._accept_choice)
        buttons.addWidget(self.continue_button)
        layout.addLayout(buttons)

        self._populate_selected_entries()
        self.finished.connect(self.deleteLater)

    def _populate_selected_entries(self) -> None:
        self.selected_list.clear()
        for index, entry in enumerate(self._entries, start=1):
            text = entry.get("title") or entry.get("id") or f"Item {index}"
            date_text = _playlist_entry_date(entry) or tr("Date unknown", "Dialogs")
            duration = _playlist_entry_duration(entry)
            duration_text = (
                _playlist_duration_text(duration) if duration is not None else tr("Duration unknown", "Dialogs")
            )
            item = QListWidgetItem(f"{index}. {text}")
            item.setData(Qt.UserRole, entry)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if index == 1 else Qt.Unchecked)
            item.setToolTip(f"{tr('Date', 'Dialogs')}: {date_text}\n{tr('Duration', 'Dialogs')}: {duration_text}")
            self.selected_list.addItem(item)
        self._update_selected_count()

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().casefold()
        for index in range(self.selected_list.count()):
            item = self.selected_list.item(index)
            entry = item.data(Qt.UserRole) or {}
            haystack = " ".join(
                [
                    str(index + 1),
                    str(entry.get("title") or ""),
                    str(entry.get("id") or ""),
                    _playlist_entry_date(entry),
                ]
            ).casefold()
            item.setHidden(bool(needle) and needle not in haystack)

    def _set_selected_enabled(self, enabled: bool) -> None:
        self._selected_widget.setEnabled(enabled)
        self.filter_edit.setEnabled(enabled)
        self.selected_list.setEnabled(enabled)
        if enabled:
            self._update_selected_count()

    def _update_selected_count(self) -> None:
        count = sum(
            1
            for index in range(self.selected_list.count())
            if self.selected_list.item(index).checkState() == Qt.Checked
        )
        self.selected_count_label.setText(tr("{count} selected", "Dialogs").format(count=count))
        self._refresh_playlist_stats()
        self.continue_button.setEnabled(
            self.video_radio.isChecked()
            or self.range_radio.isChecked()
            or self.all_radio.isChecked()
            or (self.selected_radio.isChecked() and count > 0)
        )

    def _update_continue_state(self, _checked: bool = False) -> None:
        self._update_selected_count()

    def _set_range_enabled(self, enabled: bool) -> None:
        self.start_spin.setEnabled(enabled)
        self.end_spin.setEnabled(enabled)

    def _refresh_playlist_stats(self) -> None:
        durations = [
            duration
            for duration in (_playlist_entry_duration(entry) for entry in self._entries)
            if duration is not None
        ]
        dates = [date for date in (_playlist_entry_date(entry) for entry in self._entries) if date]
        total_seconds = sum(durations)
        selected_count = sum(
            self.selected_list.item(index).checkState() == Qt.Checked for index in range(self.selected_list.count())
        )
        failed_count = sum(_playlist_entry_failed(entry) for entry in self._entries)
        date_range = f"{min(dates)} – {max(dates)}" if dates else tr("dates unavailable", "Dialogs")
        duration_summary = (
            _playlist_duration_text(total_seconds)
            if len(durations) == len(self._entries) and durations
            else tr("total duration partly unknown", "Dialogs")
        )
        self.playlist_stats_label.setText(
            tr(
                "Playlist statistics: {count} items · {duration} · dates {dates} · "
                "{failed} flagged unavailable · {selected} selected",
                "Dialogs",
            ).format(
                count=len(self._entries),
                duration=duration_summary,
                dates=date_range,
                failed=failed_count,
                selected=selected_count,
            )
        )

    def _matching_entry_indexes(self) -> list:
        date_from = self.date_from_edit.text().strip()
        date_to = self.date_to_edit.text().strip()
        title_query = self.filter_edit.text().strip().casefold()
        duration_min = self.duration_min_edit.text().strip()
        duration_max = self.duration_max_edit.text().strip()
        index_from = self.index_from_edit.text().strip()
        index_to = self.index_to_edit.text().strip()

        for value in (date_from, date_to):
            if value:
                try:
                    datetime.strptime(value, "%Y%m%d")
                except ValueError as error:
                    raise ValueError(tr("Dates must use YYYYMMDD format.", "Dialogs")) from error
        for value in (duration_min, duration_max):
            if value:
                try:
                    number = float(value)
                    if number < 0 or not math.isfinite(number):
                        raise ValueError
                except ValueError as error:
                    raise ValueError(tr("Durations must be non-negative seconds.", "Dialogs")) from error
        for value in (index_from, index_to):
            if value:
                try:
                    number = int(value)
                except ValueError as error:
                    raise ValueError(tr("Playlist indexes must be whole numbers.", "Dialogs")) from error
                if number < 1 or number > len(self._entries):
                    raise ValueError(
                        tr("Playlist indexes must be between 1 and {count}.", "Dialogs").format(
                            count=len(self._entries)
                        )
                    )
        if date_from and date_to and date_from > date_to:
            raise ValueError(tr("The start date must not be after the end date.", "Dialogs"))
        if duration_min and duration_max and float(duration_min) > float(duration_max):
            raise ValueError(tr("The minimum duration must not exceed the maximum.", "Dialogs"))
        if index_from and index_to and int(index_from) > int(index_to):
            raise ValueError(tr("The first index must not exceed the last index.", "Dialogs"))

        matching = []
        for zero_index, entry in enumerate(self._entries):
            index = zero_index + 1
            date = _playlist_entry_date(entry)
            duration = _playlist_entry_duration(entry)
            title = " ".join(
                (
                    str(entry.get("title") or ""),
                    str(entry.get("id") or ""),
                    str(index),
                )
            ).casefold()
            if date_from and (not date or date < date_from):
                continue
            if date_to and (not date or date > date_to):
                continue
            if duration_min and (duration is None or duration < float(duration_min)):
                continue
            if duration_max and (duration is None or duration > float(duration_max)):
                continue
            if title_query and title_query not in title:
                continue
            if index_from and index < int(index_from):
                continue
            if index_to and index > int(index_to):
                continue
            matching.append(zero_index)
        return matching

    def _select_matching_entries(self) -> None:
        try:
            matching = set(self._matching_entry_indexes())
        except ValueError as error:
            QMessageBox.warning(self, tr("Playlist filters", "Dialogs"), str(error))
            return
        self.selected_radio.setChecked(True)
        for index in range(self.selected_list.count()):
            item = self.selected_list.item(index)
            item.setCheckState(Qt.Checked if index in matching else Qt.Unchecked)
        self._update_selected_count()

    def _select_failed_entries(self) -> None:
        failed = [index for index, entry in enumerate(self._entries) if _playlist_entry_failed(entry)]
        self.selected_radio.setChecked(True)
        for index in range(self.selected_list.count()):
            self.selected_list.item(index).setCheckState(Qt.Checked if index in failed else Qt.Unchecked)
        self._update_selected_count()
        if not failed:
            self.selected_count_label.setText(tr("No failed or unavailable entries were identified.", "Dialogs"))

    # ------------------------------------------------------------------
    # Item 4: channel tab switching
    # ------------------------------------------------------------------

    def _switch_channel_tab(self, tab_id: str) -> None:
        """Refetch the channel's tab listing and replace the entries."""
        if tab_id == self._current_tab or not self._channel_url:
            return
        # Adopt the requested tab as current *now*, before the async
        # fetch, and remember the tab we're leaving as _previous_tab.
        #
        # Without this the "_current_tab" field was never updated after
        # a successful load (the old on_done ran `_previous_tab =
        # _current_tab` but nothing ever assigned `_current_tab` to the
        # new tab). Two consequences:
        #   * a second click on the same tab re-triggered an unnecessary
        #     fetch, because `tab_id == self._current_tab` was checked
        #     against the *old* value;
        #   * on a failed load, the revert (uncheck _current_tab, check
        #     _previous_tab) un-checked the button that had never been
        #     pressed and left the newly-selected one checked.
        #
        # Setting both fields here makes the click's *intent* the state,
        # so the failure path restores the correct button, and lets a
        # future caller read the dialog's current tab right after the
        # click rather than after the network round-trip.
        self._previous_tab = self._current_tab
        self._current_tab = tab_id
        self._set_tab_loading(True)
        tab_url = build_channel_tab_url(self._channel_url, tab_id)
        from core.utils import check_link_status as _check_link

        def on_done(result):
            self._set_tab_loading(False)
            if not result.get("valid"):
                QMessageBox.warning(
                    self,
                    tr("Channel tab load failed", "Dialogs"),
                    result.get("error") or tr("Unknown error", "Dialogs"),
                )
                # Revert the button/state.
                self._tab_buttons[self._current_tab].setChecked(False)
                self._tab_buttons[self._previous_tab].setChecked(True)
                self._current_tab = self._previous_tab
                return
            new_entries = result.get("entries") or []
            self._apply_new_entries(new_entries)

        def on_error(message):
            self._set_tab_loading(False)
            QMessageBox.warning(
                self,
                tr("Channel tab load failed", "Dialogs"),
                message,
            )
            self._tab_buttons[self._current_tab].setChecked(False)
            self._tab_buttons[self._previous_tab].setChecked(True)
            self._current_tab = self._previous_tab

        run_in_background(
            _check_link,
            tab_url,
            self._cookie_opts,
            on_done=_guarded(self, on_done),
            on_error=_guarded(self, on_error),
        )

    def _set_tab_loading(self, loading: bool) -> None:
        for btn in getattr(self, "_tab_buttons", {}).values():
            btn.setEnabled(not loading)
        self.selected_list.setEnabled(not loading and self.selected_radio.isChecked())
        self.continue_button.setEnabled(not loading and self._has_valid_choice())
        if loading:
            self.selected_count_label.setText(tr("Loading...", "Dialogs"))

    def _has_valid_choice(self) -> bool:
        return (
            self.video_radio.isChecked()
            or self.range_radio.isChecked()
            or self.all_radio.isChecked()
            or (
                self.selected_radio.isChecked()
                and any(
                    self.selected_list.item(i).checkState() == Qt.Checked for i in range(self.selected_list.count())
                )
            )
        )

    def _apply_new_entries(self, entries: list) -> None:
        """Replace the entry list after a tab switch.

        Preserves the current filter text (a user typing "2024" to find
        last year's uploads shouldn't have to retype it after flipping
        tabs), rebuilds the checkable list, and disables the
        single-video mode when its target isn't in the new tab."""
        current_filter = self.filter_edit.text()
        self._entries = list(entries)
        # The range boxes and "Entire playlist" must follow the new tab's length, not the first tab's.
        self.total_entries = len(self._entries)
        top = max(1, self.total_entries)
        self.start_spin.setRange(1, top)
        self.end_spin.setRange(1, top)
        self.end_spin.setValue(top)
        self.start_spin.setValue(min(self.start_spin.value(), top))

        # Rebuild the list widget (drops old checkbox states - that's
        # intentional: they belonged to the previous tab's entries).
        self.selected_list.blockSignals(True)
        self._populate_selected_entries()
        self.selected_list.blockSignals(False)

        # Re-apply the filter so the user's query is preserved.
        if current_filter:
            self._apply_filter(current_filter)

        # video_radio targets a specific entry. Disable it if that
        # entry isn't in the current tab, and fall back to "all" so
        # Continue remains usable.
        if self._initial_selected_title and not any(
            (e.get("title") or e.get("id") or "") == self._initial_selected_title for e in self._entries
        ):
            self.video_radio.setEnabled(False)
            if self.video_radio.isChecked():
                self.all_radio.setChecked(True)

        self._refresh_playlist_stats()
        self._update_selected_count()

    def _configuration_data(self) -> dict:
        selection_mode = next(
            (
                mode
                for mode, radio in (
                    ("video", self.video_radio),
                    ("selected", self.selected_radio),
                    ("range", self.range_radio),
                    ("all", self.all_radio),
                )
                if radio.isChecked()
            ),
            "",
        )
        return {
            "schema_version": 1,
            "playlist_title": self.playlist_title,
            "selection_mode": selection_mode,
            "range_start": self.start_spin.value(),
            "range_end": self.end_spin.value(),
            "selected_entries": [
                _playlist_entry_key(
                    self.selected_list.item(index).data(Qt.UserRole),
                    index + 1,
                )
                for index in range(self.selected_list.count())
                if self.selected_list.item(index).checkState() == Qt.Checked
            ],
            "title_filter": self.filter_edit.text(),
            "date_from": self.date_from_edit.text(),
            "date_to": self.date_to_edit.text(),
            "duration_min": self.duration_min_edit.text(),
            "duration_max": self.duration_max_edit.text(),
            "index_from": self.index_from_edit.text(),
            "index_to": self.index_to_edit.text(),
            "naming_template": self.naming_template_edit.text(),
            "reverse_order": self.reverse_order_check.isChecked(),
        }

    def _save_configuration(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("Save playlist configuration", "Dialogs"),
            "",
            tr("Playlist configuration (*.json)", "Dialogs"),
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as config_file:
                json.dump(self._configuration_data(), config_file, indent=2, ensure_ascii=False)
        except OSError as error:
            QMessageBox.critical(
                self,
                tr("Save playlist configuration", "Dialogs"),
                str(error),
            )

    def _load_configuration(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("Load playlist configuration", "Dialogs"),
            "",
            tr("Playlist configuration (*.json)", "Dialogs"),
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as config_file:
                config = json.load(config_file)
            if not isinstance(config, dict) or config.get("schema_version") != 1:
                raise ValueError(tr("Unsupported playlist configuration file.", "Dialogs"))
            saved_title = config.get("playlist_title", "")
            if not isinstance(saved_title, str):
                raise ValueError(tr("Playlist configuration contains an invalid playlist title.", "Dialogs"))
            if saved_title and saved_title != self.playlist_title:
                reply = QMessageBox.question(
                    self,
                    tr("Different playlist", "Dialogs"),
                    tr(
                        "This configuration was saved for '{saved}', but the current playlist is "
                        "'{current}'. Apply its filters and filename template anyway?",
                        "Dialogs",
                    ).format(saved=saved_title, current=self.playlist_title),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
            selection_mode = config.get("selection_mode", "")
            if selection_mode not in ("", "video", "selected", "range", "all"):
                raise ValueError(tr("Playlist configuration contains an invalid selection mode.", "Dialogs"))
            range_start = config.get("range_start", 1)
            range_end = config.get("range_end", self.total_entries)
            if (
                not isinstance(range_start, int)
                or isinstance(range_start, bool)
                or not isinstance(range_end, int)
                or isinstance(range_end, bool)
                or range_start < 1
                or range_end < range_start
                or range_end > max(1, self.total_entries)
            ):
                raise ValueError(tr("Playlist configuration contains an invalid index range.", "Dialogs"))
            for key, edit in (
                ("title_filter", self.filter_edit),
                ("date_from", self.date_from_edit),
                ("date_to", self.date_to_edit),
                ("duration_min", self.duration_min_edit),
                ("duration_max", self.duration_max_edit),
                ("index_from", self.index_from_edit),
                ("index_to", self.index_to_edit),
                ("naming_template", self.naming_template_edit),
            ):
                value = config.get(key, "")
                if not isinstance(value, str):
                    raise ValueError(tr("Playlist configuration contains invalid filters.", "Dialogs"))
                edit.setText(value)
            # Item 2: reverse order is optional in saved configs so
            # files from before the field existed still load.
            self.reverse_order_check.setChecked(bool(config.get("reverse_order", False)))
            selected_keys = config.get("selected_entries", [])
            if not isinstance(selected_keys, list) or not all(isinstance(key, str) for key in selected_keys):
                raise ValueError(tr("Playlist configuration contains an invalid selection.", "Dialogs"))
            selected_keys = set(selected_keys)
            for index in range(self.selected_list.count()):
                item = self.selected_list.item(index)
                key = _playlist_entry_key(item.data(Qt.UserRole), index + 1)
                item.setCheckState(Qt.Checked if key in selected_keys else Qt.Unchecked)
            self.start_spin.setValue(range_start)
            self.end_spin.setValue(range_end)
            radio_by_mode = {
                "video": self.video_radio,
                "selected": self.selected_radio,
                "range": self.range_radio,
                "all": self.all_radio,
            }
            radio = radio_by_mode.get(selection_mode)
            if radio is not None and radio.isEnabled():
                radio.setChecked(True)
            self._apply_filter(self.filter_edit.text())
            self._update_selected_count()
        except (OSError, json.JSONDecodeError, ValueError) as error:
            QMessageBox.critical(
                self,
                tr("Load playlist configuration", "Dialogs"),
                str(error),
            )

    def _accept_choice(self) -> None:
        if self.video_radio.isChecked():
            # Item 4: after a tab switch, the previously-selected video
            # may not be in the currently-loaded entries. Refuse rather
            # than queue a "video" mode that has nothing to resolve.
            #
            # The `self._entries and` clause is deliberate: when the
            # caller constructed the dialog with no entry list at all
            # (entries=None or entries=[]), there is nothing to check
            # against - the "not in the current tab" scenario can't
            # apply. Without this clause the guard fired on every
            # video-mode selection made by a caller that only had a
            # selected_title, which blocked the mode entirely. The
            # tab-switch safety itself is enforced separately in
            # _apply_new_entries, which disables video_radio and
            # switches to "all" when the selected title isn't in the
            # new tab's entries.
            if (
                self._initial_selected_title
                and self._entries
                and not any(
                    (e.get("title") or e.get("id") or "") == self._initial_selected_title for e in self._entries
                )
            ):
                QMessageBox.warning(
                    self,
                    tr("Selected video not available", "Dialogs"),
                    tr(
                        "The selected video isn't in the current tab. Pick a different mode or switch tabs to find it.",
                        "Dialogs",
                    ),
                )
                return
            self._choice = {"mode": "video"}
        elif self.selected_radio.isChecked():
            selected = [
                self.selected_list.item(index).data(Qt.UserRole)
                for index in range(self.selected_list.count())
                if self.selected_list.item(index).checkState() == Qt.Checked
            ]
            if not selected:
                self._update_selected_count()
                return
            self._choice = {"mode": "selected", "entries": selected}
        elif self.range_radio.isChecked():
            start = self.start_spin.value()
            end = self.end_spin.value()
            if end < start:
                self.end_spin.setValue(start)
                QMessageBox.information(
                    self,
                    tr("Check the range", "Dialogs"),
                    tr(
                        "The last item must not come before the first. The end was set to the start; "
                        "adjust it if needed and press Continue again.",
                        "Dialogs",
                    ),
                )
                return
            self._choice = {"mode": "range", "start": start, "end": end}
        else:
            self._choice = {"mode": "all", "start": 1, "end": self.total_entries}
        naming_template = self.naming_template_edit.text().strip()
        if naming_template:
            if (
                "/" in naming_template
                or "\\" in naming_template
                or ".." in naming_template
                or Path(naming_template).is_absolute()
                or (len(naming_template) >= 2 and naming_template[1] == ":")
            ):
                QMessageBox.warning(
                    self,
                    tr("Invalid filename template", "Dialogs"),
                    tr("The playlist template must be a filename and cannot contain folder paths or '..'.", "Dialogs"),
                )
                return
            self._choice["naming_template"] = naming_template
        # Item 2: reverse_order only affects the range and "all" modes -
        # "video" mode is one entry, and "selected" mode preserves the
        # user's picked order.
        if self._choice.get("mode") in ("all", "range"):
            self._choice["reverse_order"] = self.reverse_order_check.isChecked()
        self.accept()

    def choice(self) -> dict:
        return dict(self._choice)


class SearchSitesDialog(QDialog):
    """Phase 5 item 11: build a yt-dlp search expression.

    yt-dlp accepts "ytsearchN:query" as a pseudo-URL and expands it to
    a playlist of N search results. The rest of the app treats that
    playlist the same way as any other - the user clicks Download and
    gets PlaylistDownloadDialog, which becomes the result picker.

    Only YouTube search is exposed today because ytsearch is
    YouTube-specific in yt-dlp; other sites have site-specific search
    extractors but none is universal enough to offer a single "search
    everywhere" entry.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Search sites", "Dialogs"))
        self.resize(480, 220)

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                tr(
                    "Search YouTube for videos and pick which results to queue. "
                    "The results appear as a playlist when you click Download.",
                    "Dialogs",
                )
            )
        )

        query_row = QHBoxLayout()
        query_row.addWidget(QLabel(tr("Search:", "Dialogs")))
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            tr("e.g. nature documentary", "Dialogs"),
        )
        query_row.addWidget(self.query_edit, 1)
        layout.addLayout(query_row)

        count_row = QHBoxLayout()
        count_row.addWidget(QLabel(tr("Results:", "Dialogs")))
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 50)
        self.count_spin.setValue(10)
        count_row.addWidget(self.count_spin)
        count_row.addStretch(1)
        layout.addLayout(count_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "Dialogs"))
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(cancel_btn)
        self.ok_btn = QPushButton(tr("Search", "Dialogs"))
        self.ok_btn.setProperty("variant", "accent")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self._accept)
        buttons.addWidget(self.ok_btn)
        layout.addLayout(buttons)
        self.query_edit.textChanged.connect(lambda text: self.ok_btn.setEnabled(bool(text.strip())))
        self.query_edit.returnPressed.connect(self._accept)
        self.finished.connect(self.deleteLater)

    def _accept(self) -> None:
        query = self.query_edit.text().strip()
        if not query:
            return
        count = int(self.count_spin.value())
        # ytsearch accepts the query directly including spaces; no
        # encoding needed because the whole pseudo-URL is passed to
        # yt-dlp as a single string, not parsed as a real URL.
        self._result = f"ytsearch{count}:{query}"
        self.accept()

    def result_url(self) -> str:
        return getattr(self, "_result", "")
