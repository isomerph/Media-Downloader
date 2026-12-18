"""Playlist picker (Part 4) (split out of panels.py)."""

import json
import time
from collections import OrderedDict
from collections.abc import Callable

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListView,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    tr,
)
from core.processing import media as ps
from core.system.atomic_file import atomic_open
from ui.toolkit import kit as ui_kit
from ui.toolkit.kit import ExpressiveDialog, FadeStack, Segmented, Switch, TextField, color, pal

# ============================================================================
# playlist_page - Playlist picker (Part 4).
# ============================================================================

ROLE_ENTRY = Qt.UserRole + 1
ROLE_INDEX = Qt.UserRole + 2
ROLE_HAYSTACK = Qt.UserRole + 3
ROLE_THUMB = Qt.UserRole + 4


def _tr_dialogs(text: str) -> str:
    return tr(text, "Dialogs")


def _run_background(fn, *args, on_done=None, on_error=None):
    """Indirection so tests can run work synchronously."""
    # Must be the same module object main.py initialised ("tools"),
    # not the flat "qt_bridge" import, or the scheduler looks uninitialised.
    try:
        from ui.system.tools import run_in_background

        return run_in_background(fn, *args, on_done=on_done, on_error=on_error)
    except RuntimeError as error:
        if on_error is not None:
            on_error(str(error))


def _check_link(url, cookie_opts):
    from core.utils import check_link_status

    return check_link_status(url, cookie_opts)


# ---------------------------------------------------------------------------
# Thumbnails
# ---------------------------------------------------------------------------


class ThumbnailCache(QObject):
    """Small LRU of decoded thumbnails. `request(url)` never blocks: it returns
    the pixmap when cached, otherwise starts (at most MAX_ACTIVE) background
    fetches and emits `updated(url)` when one arrives."""

    updated = Signal(str)
    MAX_ITEMS = 240
    MAX_ACTIVE = 4

    def __init__(
        self,
        proxy: str = "",
        parent: QObject | None = None,
        runner: Callable | None = None,
        fetch: Callable | None = None,
    ):
        super().__init__(parent)
        self._proxy = proxy
        self._items: OrderedDict[str, QPixmap] = OrderedDict()
        self._failed: dict = {}  # url -> when it failed; retried after a minute
        self._scaled: dict = {}
        self._active = set()
        self._queue: list[str] = []
        self._runner = runner or _run_background
        self._fetch = fetch or ps.fetch_thumbnail_bytes
        self._closed = False

    def close(self) -> None:
        self._closed = True
        self._queue.clear()

    def get(self, url: str) -> QPixmap | None:
        pixmap = self._items.get(url)
        if pixmap is not None:
            self._items.move_to_end(url)
        return pixmap

    def scaled(self, url: str | None, width: int, height: int) -> QPixmap | None:
        """The cached picture scaled to fill width x height, scaled once and reused on every repaint."""
        pixmap = self._items.get(url) if url else None
        if pixmap is None or pixmap.isNull():
            return None
        key = (url, width, height)
        result = self._scaled.get(key)
        if result is None:
            result = pixmap.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self._scaled[key] = result
            while len(self._scaled) > self.MAX_ITEMS:
                self._scaled.pop(next(iter(self._scaled)))
        return result

    def request(self, url: str | None) -> QPixmap | None:
        if not url or self._closed:
            return None
        pixmap = self.get(url)
        if pixmap is not None:
            return pixmap
        failed_at = self._failed.get(url)
        if failed_at is not None:
            if time.monotonic() - failed_at < 60.0:
                return None
            del self._failed[url]
        if url in self._active or url in self._queue:
            return None
        self._queue.append(url)
        # Newest request first: the rows on screen matter more than rows scrolled past.
        self._pump()
        return None

    def _pump(self) -> None:
        while self._queue and len(self._active) < self.MAX_ACTIVE and not self._closed:
            url = self._queue.pop()
            self._active.add(url)
            self._runner(
                self._fetch,
                url,
                self._proxy,
                on_done=lambda data, u=url: self._arrived(u, data),
                on_error=lambda _m, u=url: self._arrived(u, None),
            )

    def _arrived(self, url: str, data) -> None:
        self._active.discard(url)
        if self._closed:
            return
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            self._items[url] = pixmap
            for key in [k for k in self._scaled if k[0] == url]:
                del self._scaled[key]  # a new picture for this address
            while len(self._items) > self.MAX_ITEMS:
                self._items.popitem(last=False)
            self.updated.emit(url)
        else:
            self._failed[url] = time.monotonic()
        self._pump()


# ---------------------------------------------------------------------------
# Model / proxy / view
# ---------------------------------------------------------------------------


class EntryModel(QAbstractListModel):
    selectionChanged = Signal()

    def __init__(self, entries: list | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self._entries: list = []
        self._haystacks: list[str] = []
        self._checked = set()
        self.set_entries(entries or [])

    def set_entries(self, entries: list) -> None:
        self.beginResetModel()
        self._entries = list(entries)
        self._haystacks = [ps.search_haystack(e, i + 1).lower() for i, e in enumerate(self._entries)]
        self._checked = set()
        self.endResetModel()
        self.selectionChanged.emit()

    @property
    def entries(self) -> list:
        return self._entries

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._entries)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._entries)):
            return None
        row = index.row()
        entry = self._entries[row]
        if role == Qt.DisplayRole:
            return ps.entry_title(entry, row + 1)
        if role == Qt.CheckStateRole:
            return Qt.Checked if row in self._checked else Qt.Unchecked
        if role == ROLE_ENTRY:
            return entry
        if role == ROLE_INDEX:
            return row + 1
        if role == ROLE_HAYSTACK:
            return self._haystacks[row]
        return None

    def flags(self, index):
        base = super().flags(index)
        return base | Qt.ItemIsUserCheckable if index.isValid() else base

    def setData(self, index, value, role=Qt.EditRole) -> bool:  # noqa: N802
        if role != Qt.CheckStateRole or not index.isValid():
            return False
        self._set_rows([index.row()], Qt.CheckState(value) == Qt.Checked)
        return True

    def _set_rows(self, rows, checked: bool) -> None:
        changed = [r for r in rows if (r in self._checked) != checked]
        if not changed:
            return
        for r in changed:
            (self._checked.add if checked else self._checked.discard)(r)
        lo, hi = min(changed), max(changed)
        self.dataChanged.emit(self.index(lo), self.index(hi), [Qt.CheckStateRole])
        self.selectionChanged.emit()

    def set_checked(self, rows, checked: bool) -> None:
        self._set_rows(list(rows), checked)

    def invert(self, rows) -> None:
        rows = list(rows)
        on = [r for r in rows if r in self._checked]
        off = [r for r in rows if r not in self._checked]
        self._set_rows(on, False)
        self._set_rows(off, True)

    def is_checked(self, row: int) -> bool:
        return row in self._checked

    def checked_rows(self) -> list[int]:
        return sorted(self._checked)

    def checked_entries(self) -> list:
        return [self._entries[r] for r in self.checked_rows()]

    def checked_keys(self) -> list[str]:
        return [ps.entry_key(self._entries[r], r + 1) for r in self.checked_rows()]

    def check_keys(self, keys) -> None:
        keys = set(keys)
        rows = [r for r, e in enumerate(self._entries) if ps.entry_key(e, r + 1) in keys]
        self.beginResetModel()
        self._checked = set(rows)
        self.endResetModel()
        self.selectionChanged.emit()


class SearchProxy(QSortFilterProxyModel):
    """Title search plus an optional allow-list of source rows (the filters)."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._needle = ""
        self._allowed: set | None = None

    def set_needle(self, text: str) -> None:
        self._needle = (text or "").strip().lower()
        self._refilter()

    def set_allowed(self, rows) -> None:
        self._allowed = None if rows is None else set(rows)
        self._refilter()

    def _refilter(self) -> None:
        # Qt 6.10 deprecates invalidateFilter() in favour of begin/endFilterChange().
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent) -> bool:  # noqa: N802
        if self._allowed is not None and row not in self._allowed:
            return False
        if not self._needle:
            return True
        return self._needle in self.sourceModel().index(row).data(ROLE_HAYSTACK)

    def source_rows(self) -> list[int]:
        return [self.mapToSource(self.index(i, 0)).row() for i in range(self.rowCount())]


class EntryDelegate(QStyledItemDelegate):
    ROW_H = 76
    THUMB_W, THUMB_H = 112, 63
    BOX = 20

    def __init__(self, cache: ThumbnailCache | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.cache = cache

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), self.ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        palette = pal()
        entry = index.data(ROLE_ENTRY) or {}
        number = index.data(ROLE_INDEX) or 0
        checked = index.data(Qt.CheckStateRole) == Qt.Checked
        hover = bool(option.state & QStyle.State_MouseOver)
        current = bool(option.state & QStyle.State_HasFocus) and bool(option.state & QStyle.State_Selected)
        failed = ps.entry_failed(entry)

        thumb_url = None
        try:
            thumb_url = ps.entry_thumbnail_url(entry)
            pixmap = self.cache.request(thumb_url) if self.cache is not None else None
        except Exception:
            pixmap = None

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        row = QRectF(option.rect).adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(row, 14, 14)
        if checked:
            painter.fillPath(path, color(palette["secondary_container"], 0.85))
        elif hover:
            painter.fillPath(path, color(palette["fg"], 0.06))
        if current:
            painter.setPen(QPen(QColor(palette["accent"]), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

        # check box
        box = QRectF(row.left() + 12, row.center().y() - self.BOX / 2, self.BOX, self.BOX)
        painter.setPen(Qt.NoPen)
        if checked:
            painter.setBrush(QColor(palette["accent"]))
            painter.drawRoundedRect(box, 6, 6)
            tick = QPainterPath()
            tick.moveTo(box.left() + 5, box.center().y() + 0.5)
            tick.lineTo(box.left() + 8.6, box.bottom() - 5.5)
            tick.lineTo(box.right() - 4.5, box.top() + 5.5)
            painter.setPen(QPen(QColor(palette["accent_fg"]), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(tick)
        else:
            painter.setPen(QPen(QColor(palette["outline"]), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 5, 5)

        # thumbnail
        thumb = QRectF(box.right() + 12, row.center().y() - self.THUMB_H / 2, self.THUMB_W, self.THUMB_H)
        clip = QPainterPath()
        clip.addRoundedRect(thumb, 8, 8)
        painter.fillPath(clip, QColor(palette["surface_container_high"]))
        if pixmap is not None and not pixmap.isNull():
            painter.save()
            painter.setClipPath(clip)
            scaled = self.cache.scaled(thumb_url, int(thumb.width()), int(thumb.height())) or pixmap
            painter.drawPixmap(
                int(thumb.left() + (thumb.width() - scaled.width()) / 2),
                int(thumb.top() + (thumb.height() - scaled.height()) / 2),
                scaled,
            )
            painter.restore()
        # duration chip
        seconds = ps.entry_duration(entry)
        if seconds:
            text = ps.duration_text(seconds)
            font = QFont(option.font)
            font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(text) + 10
            chip = QRectF(thumb.right() - width - 4, thumb.bottom() - 20, width, 16)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 170))
            painter.drawRoundedRect(chip, 5, 5)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(chip, Qt.AlignCenter, text)

        # text
        left = thumb.right() + 14
        width = max(0.0, row.right() - left - 12)
        title_font = QFont(option.font)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(palette["fg"]))
        title = painter.fontMetrics().elidedText(ps.entry_title(entry, number), Qt.ElideRight, int(width))
        painter.drawText(QRectF(left, row.top() + 12, width, 22), Qt.AlignVCenter | Qt.AlignLeft, title)
        meta_font = QFont(option.font)
        meta_font.setPointSizeF(max(8.0, meta_font.pointSizeF() - 1))
        painter.setFont(meta_font)
        if failed:
            painter.setPen(QColor(palette["on_error_container"]))
            meta = _tr_dialogs("Unavailable")
        else:
            painter.setPen(QColor(palette["muted"]))
            parts = [f"#{number}"]
            date = ps.date_display(ps.entry_date(entry))
            if date:
                parts.append(date)
            meta = "  ·  ".join(parts)
        painter.drawText(QRectF(left, row.top() + 36, width, 20), Qt.AlignVCenter | Qt.AlignLeft, meta)
        painter.restore()


class EntryView(QListView):
    """Click toggles; Shift+click extends from the last toggled row; Space toggles."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSelectionMode(QListView.SingleSelection)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setEditTriggers(QListView.NoEditTriggers)
        self.setFrameShape(QListView.NoFrame)
        self.setProperty("role", "entries")
        self._anchor = -1

    def _source_row(self, index) -> int:
        model = self.model()
        return model.mapToSource(index).row() if isinstance(model, QSortFilterProxyModel) else index.row()

    def _view_row(self, source_row: int) -> int:
        """Row of `source_row` in the (possibly filtered) view, or -1 when hidden."""
        model = self.model()
        if not isinstance(model, QSortFilterProxyModel):
            return source_row
        mapped = model.mapFromSource(model.sourceModel().index(source_row, 0))
        return mapped.row() if mapped.isValid() else -1

    def toggle_index(self, index, extend: bool = False) -> None:
        model = self.model()
        source = model.sourceModel() if isinstance(model, QSortFilterProxyModel) else model
        row = self._source_row(index)
        target = not source.is_checked(row)
        # The anchor is a *source* row, so filtering or re-sorting the list
        # between two clicks cannot move it onto a different entry.
        anchor_view = self._view_row(self._anchor) if self._anchor >= 0 else -1
        if extend and anchor_view >= 0:
            a, b = sorted((anchor_view, index.row()))
            rows = [self._source_row(model.index(i, 0)) for i in range(a, b + 1)]
            target = source.is_checked(self._anchor)
            source.set_checked(rows, target)
        else:
            source.set_checked([row], target)
            self._anchor = row

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and event.button() == Qt.LeftButton:
            self.toggle_index(index, bool(event.modifiers() & Qt.ShiftModifier))
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Space and self.currentIndex().isValid():
            self.toggle_index(self.currentIndex(), bool(event.modifiers() & Qt.ShiftModifier))
            event.accept()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# The picker
# ---------------------------------------------------------------------------


class PlaylistPicker(ExpressiveDialog):
    MODES = ("video", "selected", "range", "all")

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
        proxy: str = "",
        thumbnail_cache: ThumbnailCache | None = None,
        known_ids=(),
        known_urls=(),
    ):
        super().__init__(parent, tr("Download from playlist", "Dialogs"), width=780, icon="list-video")
        # Ids and normalised URLs already in the download history, so
        # "Select new only" can leave out what you've got.
        self._known_ids = set(known_ids or ())
        self._known_urls = set(known_urls or ())
        self.playlist_title = title
        self.total_entries = total_entries
        self._selected_title = selected_title or ""
        self._is_channel = is_channel
        self._channel_url = url
        self._cookie_opts = cookie_opts or {}
        self._current_tab = "videos"
        self._previous_tab = "videos"
        self._choice: dict = {}
        self._filters_ok = True
        self._finished = False  # set once the dialog is accepted or rejected

        self._owns_cache = thumbnail_cache is None  # a cache handed in is shared; only close our own
        self.cache = thumbnail_cache or ThumbnailCache(proxy, self)
        self.cache.updated.connect(lambda _u: self.list_view.viewport().update())
        self.model = EntryModel(entries or [], self)
        self.proxy = SearchProxy(self)
        self.proxy.setSourceModel(self.model)
        self.model.selectionChanged.connect(self._refresh_summary)

        body = self.body_layout
        self.subtitle = QLabel(f"{title}  ·  " + tr("{n} videos", "Dialogs").format(n=len(self.model.entries)))
        self.subtitle.setTextFormat(Qt.PlainText)
        self.subtitle.setProperty("role", "muted")
        self.subtitle.setWordWrap(True)
        body.addWidget(self.subtitle)

        self.channel_tabs: Segmented | None = None
        if is_channel:
            self.channel_tabs = Segmented(
                [
                    ("videos", _tr_dialogs("Videos")),
                    ("shorts", _tr_dialogs("Shorts")),
                    ("streams", _tr_dialogs("Live")),
                ],
                value="videos",
            )
            self.channel_tabs.valueChanged.connect(self._switch_channel_tab)
            body.addWidget(self.channel_tabs, 0, Qt.AlignLeft)

        self.scope = Segmented(
            [
                ("video", _tr_dialogs("This video")),
                ("selected", _tr_dialogs("Pick videos")),
                ("range", _tr_dialogs("Range")),
                ("all", _tr_dialogs("Everything")),
            ],
            value="selected",
        )
        self.scope.valueChanged.connect(self._on_scope)
        body.addWidget(self.scope, 0, Qt.AlignLeft)

        self.stack = FadeStack()
        body.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_video_page())
        self.stack.addWidget(self._build_selected_page())
        self.stack.addWidget(self._build_range_page())
        self.stack.addWidget(self._build_all_page())

        self.options_row = QHBoxLayout()
        self.options_row.setSpacing(12)
        self.template_field = TextField(_tr_dialogs("Filename template (optional)"), icon="pencil", clearable=True)
        self.options_row.addWidget(self.template_field, 1)
        self.reverse_label = QLabel(_tr_dialogs("Newest last"))
        self.reverse_label.setProperty("role", "muted")
        self.reverse_switch = Switch(False)
        self.reverse_switch.setToolTip(
            _tr_dialogs("Download in reverse order. Useful for channels where the newest videos appear last.")
        )
        self.options_row.addWidget(self.reverse_label)
        self.options_row.addWidget(self.reverse_switch)
        body.addLayout(self.options_row)

        self.summary = QLabel("")
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setProperty("role", "muted")
        body.addWidget(self.summary)
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setProperty("role", "error")
        self.error_label.setVisible(False)
        body.addWidget(self.error_label)

        self.save_button = ui_kit.IconPushButton(_tr_dialogs("Save…"), "save", "text")
        self.save_button.clicked.connect(self._save_configuration)
        self.load_button = ui_kit.IconPushButton(_tr_dialogs("Load…"), "folder-open", "text")
        self.load_button.clicked.connect(self._load_configuration)
        self.footer_layout.insertWidget(0, self.save_button)
        self.footer_layout.insertWidget(1, self.load_button)
        self.cancel_button = self.add_button(_tr_dialogs("Cancel"), "text", role="reject")
        self.continue_button = self.add_button(_tr_dialogs("Download"), "accent", default=True)
        self.continue_button.clicked.connect(self._accept_choice)

        self._initial_mode()
        self._refresh_summary()

    # -- pages --------------------------------------------------------------------

    def _build_video_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        self.video_label = QLabel(
            _tr_dialogs("Download only: {title}").format(
                title=self._selected_title or _tr_dialogs("not identified in playlist")
            )
        )
        self.video_label.setWordWrap(True)
        self.video_label.setTextFormat(Qt.PlainText)
        lay.addWidget(self.video_label)
        hint = QLabel(_tr_dialogs("The rest of the playlist is left alone."))
        hint.setProperty("role", "muted")
        lay.addWidget(hint)
        lay.addStretch(1)
        return page

    def _build_selected_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.search = TextField(_tr_dialogs("Search titles"), icon="search", clearable=True)
        self.search.textChanged.connect(self._on_filters_changed)
        top.addWidget(self.search, 1)
        self.filters_button = ui_kit.IconPushButton(_tr_dialogs("Filters"), "filter", "tonal")
        self.filters_button.setCheckable(True)
        self.filters_button.toggled.connect(self._toggle_filters)
        top.addWidget(self.filters_button)
        lay.addLayout(top)

        self.filters_panel = QWidget()
        grid = QHBoxLayout(self.filters_panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        self.date_from = TextField(_tr_dialogs("From date"))
        self.date_to = TextField(_tr_dialogs("To date"))
        self.duration_min = TextField(_tr_dialogs("Min seconds"))
        self.duration_max = TextField(_tr_dialogs("Max seconds"))
        self.index_from = TextField(_tr_dialogs("From #"))
        self.index_to = TextField(_tr_dialogs("To #"))
        for field in (
            self.date_from,
            self.date_to,
            self.duration_min,
            self.duration_max,
            self.index_from,
            self.index_to,
        ):
            field.textChanged.connect(self._on_filters_changed)
            grid.addWidget(field)
        for field, tip in ((self.date_from, "YYYY-MM-DD"), (self.date_to, "YYYY-MM-DD")):
            field.setToolTip(_tr_dialogs("Format: {f}").format(f=tip))
        self.filters_panel.setVisible(False)
        lay.addWidget(self.filters_panel)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.select_visible_button = QPushButton(_tr_dialogs("Select shown"))
        self.select_visible_button.setProperty("variant", "tonal")
        self.select_visible_button.clicked.connect(lambda: self.model.set_checked(self.proxy.source_rows(), True))
        self.clear_button = QPushButton(_tr_dialogs("Clear"))
        self.clear_button.setProperty("variant", "text")
        self.clear_button.clicked.connect(lambda: self.model.set_checked(self.model.checked_rows(), False))
        self.invert_button = QPushButton(_tr_dialogs("Invert"))
        self.invert_button.setProperty("variant", "text")
        self.invert_button.clicked.connect(lambda: self.model.invert(self.proxy.source_rows()))
        self.failed_button = QPushButton(_tr_dialogs("Select unavailable"))
        self.failed_button.setProperty("variant", "text")
        self.failed_button.clicked.connect(lambda: self.model.set_checked(ps.failed_indexes(self.model.entries), True))
        self.new_only_button = QPushButton(_tr_dialogs("Select new only"))
        self.new_only_button.setProperty("variant", "text")
        self.new_only_button.clicked.connect(self._select_new_only)
        for b in (
            self.select_visible_button,
            self.clear_button,
            self.invert_button,
            self.failed_button,
            self.new_only_button,
        ):
            actions.addWidget(b)
        actions.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setProperty("role", "muted")
        actions.addWidget(self.count_label)
        lay.addLayout(actions)

        self.list_view = EntryView()
        self.list_view.setModel(self.proxy)
        self.list_view.setItemDelegate(EntryDelegate(self.cache, self.list_view))
        self.list_view.setMinimumHeight(250)
        lay.addWidget(self.list_view, 1)
        self.model.modelReset.connect(self._refresh_new_only_button)
        self._refresh_new_only_button()
        return page

    def _downloaded_rows(self) -> list[int]:
        return ps.downloaded_indexes(self.model.entries, self._known_ids, self._known_urls)

    def _select_new_only(self) -> None:
        """Tick every shown entry that is not already in the history."""
        have = set(self._downloaded_rows())
        rows = [r for r in self.proxy.source_rows() if r not in have]
        self.model.set_checked(self.model.checked_rows(), False)
        self.model.set_checked(rows, True)

    def _refresh_new_only_button(self) -> None:
        have = len(self._downloaded_rows())
        self.new_only_button.setEnabled(have > 0)
        self.new_only_button.setToolTip(
            _tr_dialogs("{n} of these are already in your download history.").format(n=have)
            if have
            else _tr_dialogs("Nothing here is in your download history yet.")
        )

    def _build_range_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 12, 0, 0)
        lay = QHBoxLayout()
        total = max(1, self.total_entries)
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, total)
        self.end_spin = QSpinBox()
        self.end_spin.setRange(1, total)
        self.end_spin.setValue(total)
        self.start_spin.valueChanged.connect(self._refresh_summary)
        self.end_spin.valueChanged.connect(self._refresh_summary)
        lay.addWidget(QLabel(_tr_dialogs("From video")))
        lay.addWidget(self.start_spin)
        lay.addWidget(QLabel(_tr_dialogs("to")))
        lay.addWidget(self.end_spin)
        lay.addStretch(1)
        outer.addLayout(lay)
        outer.addStretch(1)
        return page

    def _build_all_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        self.all_label = QLabel("")
        self.all_label.setTextFormat(Qt.PlainText)
        self.all_label.setWordWrap(True)
        lay.addWidget(self.all_label)
        lay.addStretch(1)
        return page

    # -- mode ---------------------------------------------------------------------

    def _initial_mode(self) -> None:
        has_video = bool(self._selected_title)
        self.scope.setValueEnabled("video", has_video)
        self._set_mode("video" if has_video else "selected")

    def mode(self) -> str:
        return self.scope.value()

    def _set_mode(self, mode: str) -> None:
        self.scope.setValue(mode, emit=False)
        self._on_scope(mode)

    def _on_scope(self, mode) -> None:
        self.stack.setCurrentIndex(self.MODES.index(mode))
        reversible = mode in ("all", "range")
        self.reverse_switch.setEnabled(reversible)
        self.reverse_label.setEnabled(reversible)
        self.error_label.setVisible(False)
        self._refresh_summary()

    # -- filters ------------------------------------------------------------------

    def _toggle_filters(self, shown: bool) -> None:
        self.filters_panel.setVisible(shown)

    def current_filters(self) -> "ps.PlaylistFilters":
        return ps.PlaylistFilters(
            title=self.search.text(),
            date_from=self.date_from.text(),
            date_to=self.date_to.text(),
            duration_min=self.duration_min.text(),
            duration_max=self.duration_max.text(),
            index_from=self.index_from.text(),
            index_to=self.index_to.text(),
        )

    def _on_filters_changed(self, *_args) -> None:
        filters = self.current_filters()
        try:
            ps.validate_filters(filters, len(self.model.entries))
        except ValueError as error:
            self._filters_ok = False
            self.error_label.setText(str(error))
            self.error_label.setVisible(True)
            return
        self._filters_ok = True
        self.error_label.setVisible(False)
        self.proxy.set_needle("")
        if filters.is_empty():
            self.proxy.set_allowed(None)
        else:
            self.proxy.set_allowed(ps.matching_indexes(self.model.entries, filters))
        self._refresh_summary()

    # -- summary ------------------------------------------------------------------

    def _refresh_summary(self, *_args) -> None:
        mode = self.scope.value()
        entries = self.model.entries
        total = len(entries)
        if mode == "video":
            self.summary.setText(self._selected_title or _tr_dialogs("not identified in playlist"))
        elif mode == "selected":
            rows = self.model.checked_rows()
            info = ps.summarize(entries, rows)
            text = tr("{n} of {total} selected", "Dialogs").format(n=len(rows), total=total)
            if rows and info["selected_seconds"]:
                text += "  ·  " + ps.long_duration_text(info["selected_seconds"])
            self.summary.setText(text)
            self.count_label.setText(tr("{shown} shown", "Dialogs").format(shown=self.proxy.rowCount()))
        elif mode == "range":
            start, end = self.start_spin.value(), self.end_spin.value()
            if end < start:
                self.summary.setText(_tr_dialogs("The first index must not exceed the last index."))
            else:
                sub = entries[start - 1 : end]
                info = ps.summarize(sub, [])
                text = tr("{n} videos", "Dialogs").format(n=end - start + 1)
                if info["total_seconds"]:
                    text += "  ·  " + ps.long_duration_text(info["total_seconds"])
                self.summary.setText(text)
        else:
            info = ps.summarize(entries, [])
            text = tr("{n} videos", "Dialogs").format(n=total)
            if info["total_seconds"]:
                text += "  ·  " + ps.long_duration_text(info["total_seconds"])
            self.summary.setText(text)
            self.all_label.setText(_tr_dialogs("Download the whole list: ") + text)
        self.continue_button.setEnabled(self._has_valid_choice())

    def _has_valid_choice(self) -> bool:
        mode = self.scope.value()
        if mode == "selected":
            return bool(self.model.checked_rows())
        if mode == "range":
            return self.end_spin.value() >= self.start_spin.value()
        if mode == "video":
            return bool(self._selected_title)
        return self.total_entries > 0 or bool(self.model.entries)

    # -- result -------------------------------------------------------------------

    def choice(self) -> dict:
        return dict(self._choice)

    def _accept_choice(self) -> None:
        try:
            self._choice = ps.build_choice(
                self.scope.value(),
                total=self.total_entries or len(self.model.entries),
                selected_entries=self.model.checked_entries(),
                start=self.start_spin.value(),
                end=self.end_spin.value(),
                naming_template=self.template_field.text(),
                reverse_order=self.reverse_switch.isChecked(),
            )
        except ValueError as error:
            self.error_label.setText(str(error))
            self.error_label.setVisible(True)
            return
        self._finished = True
        if self._owns_cache:
            self.cache.close()
        self.accept()

    def reject(self) -> None:  # noqa: D401
        self._finished = True
        if self._owns_cache:
            self.cache.close()
        super().reject()

    # -- channel tabs -------------------------------------------------------------

    def _switch_channel_tab(self, tab_id: str) -> None:
        if tab_id == self._current_tab or not self._channel_url:
            return
        self._previous_tab = self._current_tab
        self._current_tab = tab_id
        self._set_loading(True)
        from core.utils import build_channel_tab_url

        tab_url = build_channel_tab_url(self._channel_url, tab_id)

        def revert(message: str) -> None:
            if self._finished:
                return
            self._set_loading(False)
            QMessageBox.warning(self, _tr_dialogs("Channel tab load failed"), message or _tr_dialogs("Unknown error"))
            self._current_tab = self._previous_tab
            if self.channel_tabs is not None:
                self.channel_tabs.setValue(self._previous_tab, emit=False)

        def on_done(result) -> None:
            if self._finished:
                return
            if not result.get("valid"):
                revert(result.get("error") or "")
                return
            self._set_loading(False)
            self._apply_new_entries(result.get("entries") or [])

        _run_background(_check_link, tab_url, self._cookie_opts, on_done=on_done, on_error=revert)

    def _set_loading(self, loading: bool) -> None:
        if self.channel_tabs is not None:
            self.channel_tabs.setEnabled(not loading)
        self.list_view.setEnabled(not loading)
        if loading:
            self.summary.setText(_tr_dialogs("Loading..."))
            self.continue_button.setEnabled(False)
        else:
            self._refresh_summary()

    def _apply_new_entries(self, entries: list) -> None:
        self.model.set_entries(entries)
        self.list_view._anchor = -1  # the old anchor row is a different video now
        self._on_filters_changed()
        self.subtitle.setText(f"{self.playlist_title}  ·  " + tr("{n} videos", "Dialogs").format(n=len(entries)))
        self.total_entries = len(entries)
        self.start_spin.setRange(1, max(1, len(entries)))
        self.end_spin.setRange(1, max(1, len(entries)))
        self.end_spin.setValue(max(1, len(entries)))
        in_tab = any((e.get("title") or e.get("id") or "") == self._selected_title for e in entries)
        if self._selected_title and not in_tab:
            self.scope.setValueEnabled("video", False)
            if self.scope.value() == "video":
                self._set_mode("all")
        self._refresh_summary()

    # -- saved configurations -----------------------------------------------------

    def configuration_data(self) -> dict:
        return ps.build_config(
            playlist_title=self.playlist_title,
            mode=self.scope.value(),
            range_start=self.start_spin.value(),
            range_end=self.end_spin.value(),
            selected_keys=self.model.checked_keys(),
            texts={
                "title_filter": self.search.text(),
                "date_from": self.date_from.text(),
                "date_to": self.date_to.text(),
                "duration_min": self.duration_min.text(),
                "duration_max": self.duration_max.text(),
                "index_from": self.index_from.text(),
                "index_to": self.index_to.text(),
                "naming_template": self.template_field.text(),
            },
            reverse_order=self.reverse_switch.isChecked(),
        )

    def apply_configuration(self, config) -> None:
        parsed = ps.parse_config(config, self.total_entries)
        texts = parsed["texts"]
        for key, field in (
            ("title_filter", self.search),
            ("date_from", self.date_from),
            ("date_to", self.date_to),
            ("duration_min", self.duration_min),
            ("duration_max", self.duration_max),
            ("index_from", self.index_from),
            ("index_to", self.index_to),
            ("naming_template", self.template_field),
        ):
            field.setText(texts[key])
        self.reverse_switch.setChecked(parsed["reverse_order"])
        self.model.check_keys(parsed["selected_keys"])
        self.start_spin.setValue(parsed["range_start"])
        self.end_spin.setValue(parsed["range_end"])
        mode = parsed["mode"]
        if mode and not (mode == "video" and not self._selected_title):
            self._set_mode(mode)
        self._on_filters_changed()

    def _save_configuration(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, _tr_dialogs("Save playlist configuration"), "", _tr_dialogs("Playlist configuration (*.json)")
        )
        if not path:
            return
        try:
            with atomic_open(path, encoding="utf-8") as handle:
                json.dump(self.configuration_data(), handle, indent=2, ensure_ascii=False)
        except OSError as error:
            QMessageBox.critical(self, _tr_dialogs("Save playlist configuration"), str(error))

    def _load_configuration(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, _tr_dialogs("Load playlist configuration"), "", _tr_dialogs("Playlist configuration (*.json)")
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as handle:
                config = json.load(handle)
            saved = config.get("playlist_title", "") if isinstance(config, dict) else ""
            if isinstance(saved, str) and saved and saved != self.playlist_title:
                reply = QMessageBox.question(
                    self,
                    _tr_dialogs("Different playlist"),
                    tr(
                        "This configuration was saved for '{saved}', but the current playlist is "
                        "'{current}'. Apply its filters and filename template anyway?",
                        "Dialogs",
                    ).format(saved=saved, current=self.playlist_title),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
            self.apply_configuration(config)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            QMessageBox.critical(self, _tr_dialogs("Load playlist configuration"), str(error))
