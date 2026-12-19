"""QueueBuildMixin: part of QueueWidget (see lists_queue_widget.py).

Split out of lists_queue_widget.py so no single file holds the whole window."""

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    MAX_CONCURRENT_DOWNLOADS_CAP,
    MIN_CONCURRENT_DOWNLOADS,
    QUEUE_FILTER_DEBOUNCE_MS,
    SPEED_LIMIT_MAP,
    SPEED_LIMIT_OPTIONS,
    tr,
)
from core.downloads.bandwidth_profiles import PROFILES
from core.downloads.queue_manager import QueueManager
from core.utils import (
    open_file,
    parse_speed,
)
from ui.queue_view.lists_queue_cards import QUEUE_DRAG_MIME, QueueGroupHeader, QueueItemCard, _muted
from ui.queue_view.progress_graphs import SegmentMap, SpeedGraph
from ui.toolkit import kit as ui_kit


class QueueBuildMixin:
    """One slice of QueueWidget's methods; QueueWidget inherits them all."""

    def __init__(self, manager: QueueManager, dark_mode_getter, parent: QWidget | None = None):
        super().__init__(parent)
        self.manager = manager
        self._dark_mode_getter = dark_mode_getter
        self._tree_items: dict[str, QTreeWidgetItem] = {}
        self._progress_bars: dict[str, QProgressBar] = {}
        self._cards: dict[str, QueueItemCard] = {}
        self._group_headers: dict[str, QueueGroupHeader] = {}
        self._undo_batch: dict | None = None
        self._undo_after_id: QTimer | None = None
        self._view_mode: str = self.VIEW_CARDS
        self._selected_item_id: str | None = None
        # Optional callable(url: str) -> Optional[QPixmap], set by
        # main.py after construction. When present, queue cards look up
        # the same thumbnail cache the Download page uses.
        self.thumbnail_provider = None

        self._build()
        self._wire_manager()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # -- Settings popover: limits, schedule and notifications ------------
        # Everyday actions stay on the page; rarely changed settings sit one click away.
        self.settings_popover = QFrame(self, Qt.Popup)
        self.settings_popover.setObjectName("queueSettingsPopover")
        pop = QVBoxLayout(self.settings_popover)
        pop.setContentsMargins(14, 12, 14, 12)
        pop.setSpacing(10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(MIN_CONCURRENT_DOWNLOADS, MAX_CONCURRENT_DOWNLOADS_CAP)
        self.concurrency_spin.setValue(2)
        self.concurrency_spin.setFixedWidth(64)
        self.concurrency_spin.setToolTip(tr("How many downloads may run at once", "QueueWidget"))
        self.concurrency_spin.setAccessibleName(tr("Parallel downloads limit", "QueueWidget"))
        self.concurrency_spin.valueChanged.connect(self.manager.set_max_concurrent)
        grid.addWidget(QLabel(tr("Parallel:", "QueueWidget")), 0, 0)
        grid.addWidget(self.concurrency_spin, 0, 1)
        grid.addWidget(ui_kit.help_button("parallel"), 0, 2)

        self.per_domain_spin = QSpinBox()
        self.per_domain_spin.setRange(1, MAX_CONCURRENT_DOWNLOADS_CAP)
        self.per_domain_spin.setValue(2)
        self.per_domain_spin.setFixedWidth(64)
        self.per_domain_spin.setToolTip(tr("Maximum simultaneous downloads from the same website", "QueueWidget"))
        self.per_domain_spin.setAccessibleName(tr("Site concurrency limit", "QueueWidget"))
        self.per_domain_spin.valueChanged.connect(self.manager.set_max_concurrent_per_domain)
        grid.addWidget(QLabel(tr("Site limit:", "QueueWidget")), 1, 0)
        grid.addWidget(self.per_domain_spin, 1, 1)
        grid.addWidget(ui_kit.help_button("site_limit"), 1, 2)

        self.speed_limit_combo = QComboBox()
        self.speed_limit_combo.addItems(SPEED_LIMIT_OPTIONS)
        self.speed_limit_combo.setMinimumWidth(120)
        self.speed_limit_combo.setAccessibleName(tr("Speed limit", "QueueWidget"))
        self.speed_limit_combo.currentTextChanged.connect(self._on_speed_limit_changed)
        grid.addWidget(QLabel(tr("Speed limit:", "QueueWidget")), 2, 0)
        grid.addWidget(self.speed_limit_combo, 2, 1)
        grid.addWidget(ui_kit.help_button("speed_limit"), 2, 2)

        self.custom_speed_edit = QLineEdit()
        self.custom_speed_edit.setFixedWidth(120)
        self.custom_speed_edit.setEnabled(False)
        self.custom_speed_edit.setVisible(False)
        self.custom_speed_edit.setPlaceholderText(tr("e.g. 500K, 1.5M", "QueueWidget"))
        self.custom_speed_edit.setToolTip(
            tr(
                'Custom rate limit. Accepts a K, M, or G suffix ("1.5M" '
                "= 1.5 MB/s). A bare number is interpreted as KB/s.",
                "QueueWidget",
            )
        )
        self.custom_speed_edit.setAccessibleName(tr("Custom speed limit", "QueueWidget"))
        self.custom_speed_edit.textChanged.connect(self._on_custom_speed_changed)
        grid.addWidget(self.custom_speed_edit, 3, 1)

        self.scheduled_start_edit = QLineEdit()
        self.scheduled_start_edit.setFixedWidth(120)
        self.scheduled_start_edit.setPlaceholderText(tr("HH:MM", "QueueWidget"))
        self.scheduled_start_edit.setAccessibleName(tr("Start time", "QueueWidget"))
        self.scheduled_start_edit.setToolTip(
            tr(
                "HH:MM (optional) - leave blank to start immediately.\n"
                "Recurring: append 'daily', 'weekdays', 'weekend', or a "
                "comma-separated day list (mon,wed,fri), e.g. '22:00 daily'.",
                "QueueWidget",
            )
        )
        # Validate on every keystroke for the red border, commit only when editing finishes
        # (typing "22:00" must not recompute the schedule once per character).
        self.scheduled_start_edit.textChanged.connect(self._on_schedule_text_changed)
        self.scheduled_start_edit.editingFinished.connect(self._on_schedule_editing_finished)
        grid.addWidget(QLabel(tr("Start at:", "QueueWidget")), 4, 0)
        grid.addWidget(self.scheduled_start_edit, 4, 1)

        # Presets set the two controls above in one step; the box goes back to its heading so it never lies.
        self.preset_combo = QComboBox()
        self.preset_combo.addItem(tr("Choose a preset...", "QueueWidget"))
        for _name, _parallel, _limit in PROFILES:
            self.preset_combo.addItem(tr(_name, "QueueWidget"), _name)
        self.preset_combo.setAccessibleName(tr("Bandwidth preset", "QueueWidget"))
        self.preset_combo.setToolTip(
            tr("Set the number of parallel downloads and the speed limit together.", "QueueWidget")
        )
        self.preset_combo.activated.connect(self._apply_preset)
        grid.addWidget(QLabel(tr("Preset:", "QueueWidget")), 5, 0)
        grid.addWidget(self.preset_combo, 5, 1)
        pop.addLayout(grid)

        self.queues_btn = QPushButton(tr("Queues...", "QueueWidget"))
        self.queues_btn.setToolTip(
            tr("Named queues with their own limit, pause switch and time window.", "QueueWidget")
        )
        self.queues_btn.clicked.connect(self._edit_queues)
        pop.addWidget(self.queues_btn, 0, Qt.AlignLeft)

        self.notify_on_complete_check = QCheckBox(tr("Notify when a download completes", "QueueWidget"))
        self.notify_on_complete_check.setChecked(self.manager.notify_on_complete)
        self.notify_on_complete_check.toggled.connect(self._on_notify_settings_changed)
        pop.addWidget(self.notify_on_complete_check)
        self.notify_all_done_check = QCheckBox(tr("Only notify once, when the whole queue finishes", "QueueWidget"))
        self.notify_all_done_check.setChecked(self.manager.notify_only_when_all_done)
        self.notify_all_done_check.setEnabled(self.manager.notify_on_complete)
        self.notify_all_done_check.toggled.connect(self._on_notify_settings_changed)
        pop.addWidget(self.notify_all_done_check)

        self.settings_btn = ui_kit.IconPushButton("", "settings", None, 16)
        self.settings_btn.setObjectName("queueSettingsButton")
        self.settings_btn.setAccessibleName(tr("Queue settings", "QueueWidget"))
        self.settings_btn.clicked.connect(self._show_settings_popover)
        self.concurrency_spin.valueChanged.connect(self._refresh_settings_summary)
        self.speed_limit_combo.currentTextChanged.connect(self._refresh_settings_summary)
        self.custom_speed_edit.textChanged.connect(self._refresh_settings_summary)
        self.scheduled_start_edit.textChanged.connect(self._refresh_settings_summary)
        self._refresh_settings_summary()

        # -- One toolbar: labelled bulk actions, More, filter, view ----------
        bulk = ui_kit.FlowLayout(h_spacing=8, v_spacing=6)  # wraps in a narrow window
        pause_all_btn = ui_kit.IconPushButton(tr("Pause all", "QueueWidget"), "pause", None, 16)
        pause_all_btn.setToolTip(tr("Pause every running download", "QueueWidget"))
        pause_all_btn.clicked.connect(lambda _c=False: self._pause_all())
        bulk.addWidget(pause_all_btn)
        resume_all_btn = ui_kit.IconPushButton(tr("Resume all", "QueueWidget"), "play", None, 16)
        resume_all_btn.setToolTip(tr("Resume every paused download", "QueueWidget"))
        resume_all_btn.clicked.connect(lambda _c=False: self._resume_all())
        bulk.addWidget(resume_all_btn)
        cancel_all_btn = ui_kit.IconPushButton(tr("Cancel all", "QueueWidget"), "x", None, 16)
        cancel_all_btn.setToolTip(tr("Cancel every queued and running download", "QueueWidget"))
        cancel_all_btn.clicked.connect(lambda _c=False: self._cancel_all())
        bulk.addWidget(cancel_all_btn)

        more_btn = QToolButton()
        more_btn.setText(tr("More", "QueueWidget"))
        more_btn.setPopupMode(QToolButton.InstantPopup)
        more_menu = QMenu(more_btn)
        more_menu.addAction(tr("Open download folder", "QueueWidget"), lambda: self.open_folder_requested.emit(""))
        more_menu.addAction(tr("Clear completed / failed", "QueueWidget"), self._clear_completed)
        more_menu.addSeparator()
        more_menu.addAction(tr("Retry Failed", "QueueWidget"), self._retry_all_failed)
        self.retry_reason_menu = more_menu.addMenu(tr("Retry failed by reason", "QueueWidget"))
        self.retry_reason_menu.aboutToShow.connect(self._fill_retry_reason_menu)
        more_menu.addAction(tr("Remove Failed", "QueueWidget"), self._remove_all_failed)
        more_menu.addSeparator()
        for fmt in ("json", "csv", "html"):
            more_menu.addAction(
                tr(f"Export report ({fmt.upper()})...", "QueueWidget"),
                lambda f=fmt: self.report_export_requested.emit(f),
            )
        more_btn.setMenu(more_menu)
        bulk.addWidget(more_btn)
        bulk.addWidget(self.settings_btn)
        self.details_btn = QToolButton()
        self.details_btn.setText(tr("Details", "QueueWidget"))
        self.details_btn.setCheckable(True)
        self.details_btn.setToolTip(tr("Show or hide the details of the selected download", "QueueWidget"))
        self.details_btn.setAccessibleName(tr("Show details pane", "QueueWidget"))
        self.details_btn.toggled.connect(self._toggle_details)
        bulk.addWidget(self.details_btn)

        self.filter_edit = QLineEdit()
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(180)
        self.filter_edit.setPlaceholderText(tr("Filter by title, URL or folder", "QueueWidget"))
        self.filter_edit.setToolTip(tr("Filter by title, URL or folder", "QueueWidget"))
        self.filter_edit.setAccessibleName(tr("Filter queue by title, URL or folder", "QueueWidget"))
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.timeout.connect(self._apply_filter)
        self.filter_edit.textChanged.connect(lambda: self._filter_timer.start(QUEUE_FILTER_DEBOUNCE_MS))
        bulk.addWidget(self.filter_edit)

        # Cards / Table toggle. QButtonGroup keeps them mutually exclusive.
        self.view_toggle = QWidget()
        self.view_toggle.setObjectName("queueViewToggle")
        toggle_layout = QHBoxLayout(self.view_toggle)
        toggle_layout.setContentsMargins(2, 2, 2, 2)
        toggle_layout.setSpacing(2)

        self.cards_view_btn = QToolButton()
        self.cards_view_btn.setText(tr("Cards", "QueueWidget"))
        self.cards_view_btn.setCheckable(True)
        self.cards_view_btn.setChecked(True)
        toggle_layout.addWidget(self.cards_view_btn)

        self.table_view_btn = QToolButton()
        self.table_view_btn.setText(tr("Table", "QueueWidget"))
        self.table_view_btn.setCheckable(True)
        toggle_layout.addWidget(self.table_view_btn)

        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self._view_group.addButton(self.cards_view_btn)
        self._view_group.addButton(self.table_view_btn)
        self.cards_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_CARDS))
        self.table_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_TABLE))
        bulk.addWidget(self.view_toggle)
        # The combined speed graph is off until asked for.
        self.speed_btn = QToolButton()
        self.speed_btn.setText(tr("Speed graph", "QueueWidget"))
        self.speed_btn.setCheckable(True)
        self.speed_btn.setToolTip(tr("Show or hide the combined download speed graph", "QueueWidget"))
        self.speed_btn.toggled.connect(self._toggle_total_graph)
        bulk.addWidget(self.speed_btn)
        layout.addLayout(bulk)

        # -- Summary and overall progress (one compact row) ------------------
        progress_row = QHBoxLayout()
        self.summary_label = _muted(tr("Nothing queued yet", "QueueWidget"))
        progress_row.addWidget(self.summary_label)
        self.overall_progress_label = _muted("")
        progress_row.addWidget(self.overall_progress_label, 1)
        self.overall_progress_bar = QProgressBar()
        self.overall_progress_bar.setFixedWidth(150)
        self.overall_progress_bar.setTextVisible(False)
        progress_row.addWidget(self.overall_progress_bar)
        layout.addLayout(progress_row)
        # The combined speed of everything that is downloading; shown while something moved in the last two minutes.
        self.total_graph = SpeedGraph(name=tr("Overall speed graph", "QueueWidget"), compact=True)
        self.total_graph.setVisible(False)
        layout.addWidget(self.total_graph)
        self._total_timer = QTimer(self)
        self._total_timer.setInterval(1000)
        self._total_timer.timeout.connect(self._tick_total_speed)
        self._total_timer.start()

        # The combined speed of everything that is downloading; shown only while the Speed graph button is on.
        self.total_graph = SpeedGraph(name=tr("Overall speed graph", "QueueWidget"))
        self.total_graph.setFixedHeight(80)
        self.total_graph.setVisible(False)
        layout.addWidget(self.total_graph)
        self._total_timer = QTimer(self)
        self._total_timer.setInterval(1000)
        self._total_timer.timeout.connect(self._tick_total_speed)
        self._total_timer.start()

        # -- Content stack: empty / cards / tree ---------------------------
        self.content_stack = QStackedWidget()

        self.empty_state = ui_kit.EmptyState(
            "inbox",
            tr("Your queue is empty", "QueueWidget"),
            tr("Add a link on the Download page to start a download.", "QueueWidget"),
            tr("Clear filter", "QueueWidget"),
            lambda: self.filter_edit.clear(),
        )
        self.empty_state.action_button.setVisible(False)

        self.cards_scroll = QScrollArea()
        self.cards_scroll.setObjectName("queueCardsScroll")
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setFrameShape(QScrollArea.NoFrame)
        self._cards_host = QWidget()
        self.cards_scroll.setWidget(self._cards_host)
        self._cards_layout = QVBoxLayout(self._cards_host)
        self._cards_layout.setContentsMargins(2, 2, 2, 2)
        self._cards_layout.setSpacing(8)
        self._cards_layout.addStretch(1)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels(
            [
                tr(h, "QueueWidget")
                for h in [
                    "Title / URL",
                    "Status",
                    "Priority",
                    "Progress",
                    "Size",
                    "Speed",
                    "ETA",
                ]
            ]
        )
        self.tree.setColumnWidth(0, 320)
        # Size column: "downloaded / total" while downloading, final
        # file size when done, dash otherwise. The widest realistic
        # value is something like "1.2 GB / 3.4 GB", so 130px keeps
        # the numbers readable without truncation on any platform.
        self.tree.setColumnWidth(4, 130)
        self.tree.setAlternatingRowColors(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection_changed)
        self.tree.setSelectionMode(QTreeWidget.ExtendedSelection)

        self.content_stack.addWidget(self.empty_state)
        self.content_stack.addWidget(self.cards_scroll)
        self.content_stack.addWidget(self.tree)
        # The list and the details pane share a splitter: the pane sits beside the list on a wide window.
        self.detail_split = QSplitter(Qt.Vertical)
        self.detail_split.setChildrenCollapsible(False)
        self.detail_split.addWidget(self.content_stack)
        layout.addWidget(self.detail_split, 1)

        # -- Detail panel: hidden when nothing is selected ----------------
        self.detail_container = QWidget()
        detail_layout = QVBoxLayout(self.detail_container)
        detail_layout.setContentsMargins(0, 4, 0, 0)
        detail_layout.setSpacing(4)
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setDocumentMode(True)
        overview = QWidget()
        overview_layout = QVBoxLayout(overview)
        overview_layout.setContentsMargins(0, 6, 0, 0)
        overview_layout.setSpacing(4)
        self.detail_label = _muted("")
        overview_layout.addWidget(self.detail_label)
        self.detail_progress = QProgressBar()
        self.detail_progress.setTextVisible(False)
        overview_layout.addWidget(self.detail_progress)
        self.segment_map = SegmentMap()
        self.segment_map.setVisible(False)
        overview_layout.addWidget(self.segment_map)
        self.speed_graph = SpeedGraph()
        self.speed_graph.setVisible(False)
        overview_layout.addWidget(self.speed_graph)
        overview_layout.addStretch(1)
        self.detail_tabs.addTab(overview, tr("Overview", "QueueWidget"))
        self.detail_activity = QPlainTextEdit()
        self.detail_activity.setReadOnly(True)
        self.detail_activity.setAccessibleName(tr("Activity of the selected download", "QueueWidget"))
        self.detail_tabs.addTab(self.detail_activity, tr("Activity", "QueueWidget"))
        self.detail_files = QPlainTextEdit()
        self.detail_files.setReadOnly(True)
        self.detail_files.setAccessibleName(tr("Files of the selected download", "QueueWidget"))
        self.detail_tabs.addTab(self.detail_files, tr("Files", "QueueWidget"))
        self.detail_tabs.currentChanged.connect(lambda _i: self._refresh_detail_tabs())
        detail_layout.addWidget(self.detail_tabs)
        self.detail_container.setVisible(False)
        self.detail_container.setMinimumWidth(260)
        self.detail_label.setWordWrap(True)
        self.detail_split.addWidget(self.detail_container)
        self.detail_split.setStretchFactor(0, 1)

        layout.addWidget(
            _muted(
                tr(
                    "Right-click a card for more actions - pause, resume, cancel, "
                    "retry, remove, open file/folder, download again, reorder, set priority",
                    "QueueWidget",
                )
            )
        )

        # -- Undo bar ------------------------------------------------------
        self.undo_bar = QWidget()
        self.undo_bar.setObjectName("undoBar")
        undo_layout = QHBoxLayout(self.undo_bar)
        self.undo_label = QLabel("")
        undo_layout.addWidget(self.undo_label)
        undo_btn = QPushButton(tr("Undo", "QueueWidget"))
        undo_btn.clicked.connect(self._undo_last_remove)
        undo_layout.addWidget(undo_btn)
        dismiss_btn = QPushButton(tr("Dismiss", "QueueWidget"))
        dismiss_btn.setFixedWidth(80)
        dismiss_btn.clicked.connect(self._hide_undo_bar)
        undo_layout.addWidget(dismiss_btn)
        undo_layout.addStretch(1)
        self.undo_bar.setVisible(False)
        layout.addWidget(self.undo_bar)

        # -- Keyboard shortcuts on the tree view only ----------------------
        self.tree.installEventFilter(self)
        # Clicking the empty space around the cards clears the selection; dropping a card there reorders.
        self._cards_host.installEventFilter(self)
        self._cards_host.setAcceptDrops(True)
        self.cards_scroll.viewport().installEventFilter(self)
        self.tree.setToolTip(
            tr(
                "Delete: remove \u00b7 Space: pause/resume \u00b7 Enter: open file or "
                "error details \u00b7 Ctrl+R: retry failed \u00b7 Ctrl+\u2191/\u2193: reorder "
                "\u00b7 right-click several rows for bulk actions",
                "QueueWidget",
            )
        )

    def eventFilter(self, obj, event) -> bool:
        if obj is self._cards_host and event.type() in (
            QEvent.DragEnter,
            QEvent.DragMove,
            QEvent.Drop,
        ):
            if event.mimeData().hasFormat(QUEUE_DRAG_MIME):
                event.acceptProposedAction()
                if event.type() == QEvent.Drop:
                    self._drop_card(bytes(event.mimeData().data(QUEUE_DRAG_MIME)).decode(), event.position().toPoint())
                return True
        if (
            obj in (self._cards_host, self.cards_scroll.viewport())
            and event.type() == QEvent.MouseButtonPress
            and self._selected_item_id is not None
        ):
            self._set_selected_item(None)
        if obj is self.tree and event.type() == QEvent.KeyPress:
            key = event.key()
            rows = self._selected_item_ids()
            if key == Qt.Key_Delete and rows:
                self._remove_items_with_undo(rows, tr("Removed", "QueueWidget"))
                return True
            if key == Qt.Key_Up and event.modifiers() & Qt.ControlModifier and len(rows) == 1:
                self.manager.move_item(rows[0], "up")
                return True
            if key == Qt.Key_Down and event.modifiers() & Qt.ControlModifier and len(rows) == 1:
                self.manager.move_item(rows[0], "down")
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter) and len(rows) == 1:
                item = self.manager.get_item(rows[0])
                if item and item["status"] == "Done" and item.get("file_path"):
                    open_file(item["file_path"])
                    return True
                if item and item["status"] == "Failed":
                    self._show_error_details(rows[0])
                    return True
            if key == Qt.Key_R and event.modifiers() & Qt.ControlModifier and rows:
                failed = self._bulk_buckets(rows)
                redo = failed["failed"] + failed["canceled"]
                if redo:
                    self._bulk_retry(redo)
                return True
            if key == Qt.Key_Space and len(rows) == 1:
                item = self.manager.get_item(rows[0])
                if item:
                    if item["status"] == "Downloading":
                        self.manager.pause_item(rows[0])
                    elif item["status"] == "Paused":
                        self.manager.resume_item(rows[0])
                return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------
    # Speed limit
    # ------------------------------------------------------------------

    def _show_settings_popover(self) -> None:
        pop = self.settings_popover
        pop.adjustSize()
        pop.move(self.settings_btn.mapToGlobal(self.settings_btn.rect().bottomLeft()))
        pop.show()

    def settings_summary(self) -> str:
        """e.g. "2 at a time - unlimited": what the Queue settings button shows."""
        speed = self.speed_limit_combo.currentText()
        if speed == "Custom":
            speed = self.custom_speed_edit.text().strip() or tr("custom", "QueueWidget")
        elif speed == "Unlimited":
            speed = tr("unlimited", "QueueWidget")
        text = tr("{n} at a time", "QueueWidget").format(n=self.concurrency_spin.value()) + " \u00b7 " + speed
        if self.scheduled_start_edit.text().strip():
            text += " \u00b7 " + self.scheduled_start_edit.text().strip()
        return text

    def _refresh_settings_summary(self, *_args) -> None:
        text = self.settings_summary()
        self.settings_btn.setText(tr("Queue settings", "QueueWidget") + ": " + text)
        self.settings_btn.setToolTip(
            tr("Parallel downloads, site and speed limits, start time, notifications", "QueueWidget")
        )

    def _on_speed_limit_changed(self, choice: str) -> None:
        is_custom = choice == "Custom"
        self.custom_speed_edit.setEnabled(is_custom)
        self.custom_speed_edit.setVisible(is_custom)

    def _on_schedule_text_changed(self, text: str) -> None:
        """Update the red-border / tooltip state only - never commit.

        Committing happens from editingFinished (user typed something
        and moved focus away or hit Enter) or from an explicit
        commit_scheduled_start() call (settings-load paths in main.py,
        and the Settings page's mirror edit). Until then the manager
        keeps whatever value it had.

        A blank field is deliberately considered valid: "no schedule"
        is a legal, intended state, and painting a red border on a
        field the user just cleared would be misleading."""
        invalid = bool(text.strip()) and not QueueManager.is_valid_schedule_time(text)
        self.scheduled_start_edit.setProperty("invalid", invalid)
        # QSS doesn't re-evaluate dynamic properties on its own; the
        # unpolish/polish pair forces the style to re-read them. Same
        # pattern as queue_widget._on_custom_speed_changed and
        # link_card.set_selected.
        self.scheduled_start_edit.style().unpolish(self.scheduled_start_edit)
        self.scheduled_start_edit.style().polish(self.scheduled_start_edit)
        self.scheduled_start_edit.setToolTip(
            tr(
                "Not a valid schedule. Use HH:MM, or HH:MM followed by "
                "daily / weekdays / weekend / a comma-separated day list "
                "(e.g. '22:00 daily').",
                "QueueWidget",
            )
            if invalid
            else tr(
                "HH:MM (optional) - leave blank to start immediately.\n"
                "Recurring: append 'daily', 'weekdays', 'weekend', or a "
                "comma-separated day list (mon,wed,fri).",
                "QueueWidget",
            )
        )

    def _on_schedule_editing_finished(self) -> None:
        """Called by the field's own editingFinished signal (focus loss
        or Enter). Delegates to commit_scheduled_start so the same
        validation path is used by the two programmatic entry points."""
        self.commit_scheduled_start()

    def commit_scheduled_start(self) -> None:
        """Public commit path. Reads the field's current text and hands
        it to the manager only if it passes validation.

        Called from:
          * the field's own editingFinished (user finished typing);
          * main.py after a settings-load setText, so the manager's pin
            is seeded from the restored value rather than left stale;
          * the Settings page's mirror edit's editingFinished, so a
            value typed there reaches the manager through the same
            validation rule.

        Invalid text is deliberately NOT forwarded - the red border is
        the entire feedback, and the manager keeps its previous value
        (usually the last valid one, or the default empty string on
        first launch). The user can then fix the field or clear it
        without the queue ever having seen the malformed value."""
        text = self.scheduled_start_edit.text()
        if QueueManager.is_valid_schedule_time(text):
            self.manager.set_scheduled_start(text)

    def load_scheduled_start(self, text: str) -> None:
        """Load a value from persisted settings and commit it to the
        manager *unconditionally*, even if invalid.

        This is the one path where an invalid value is allowed to reach
        the manager. The reason is the notification: when the queue has
        pending work and the schedule field is malformed, the manager's
        _try_start_next fires a one-time user-facing notice explaining
        why downloads are being held. If settings load an invalid
        value, that notice is exactly the behaviour a user wants - it
        tells them the saved field is broken and needs correcting.
        User typing goes through commit_scheduled_start instead, which
        filters invalid text so the notification doesn't fire once per
        keystroke.

        Note the ordering contract with restore_schedule_target: this
        method commits first (seeding the pin from "now" or clearing it
        for an invalid value), and the caller then calls
        restore_schedule_target to override the pin with the persisted
        one. Both are called back-to-back from main.py."""
        self.scheduled_start_edit.setText(text)
        self.manager.set_scheduled_start(text)

    def _on_custom_speed_changed(self, text: str) -> None:
        """Mark the custom-speed field with a red border when the text
        can't be parsed. The value is still saved to settings as-is
        (persistence.validate_settings accepts any string for
        "custom_speed"), so the user can come back and fix a typo
        later without losing what they typed - the border just tells
        them the field is doing nothing until it's corrected.

        Empty text is deliberately valid: clearing the field is the
        intended way to remove a custom limit, and a red border on an
        empty field would be confusing. The apply-from-settings path
        re-runs this via the widget's own textChanged, so a bad value
        loaded from disk also paints the border."""
        invalid = bool(text.strip()) and parse_speed(text) is None
        self.custom_speed_edit.setProperty("invalid", invalid)
        # QSS doesn't re-evaluate dynamic properties on its own -
        # setProperty alone does nothing visible. The unpolish/polish
        # pair forces the style to re-read the property and re-apply
        # the matching rule.
        self.custom_speed_edit.style().unpolish(self.custom_speed_edit)
        self.custom_speed_edit.style().polish(self.custom_speed_edit)

    def _on_notify_settings_changed(self, _checked: bool = False) -> None:
        on_complete = self.notify_on_complete_check.isChecked()
        self.notify_all_done_check.setEnabled(on_complete)
        self.manager.set_notify_settings(on_complete, self.notify_all_done_check.isChecked())

    def speed_limit_bytes(self) -> int | None:
        """Bytes/sec for the current speed-limit choice, or None for
        "no limit".

        The custom branch delegates to utils.parse_speed, which
        understands "1.5M", "500K", "2G", and a bare number (KB/s).
        Before this, the code did float(text) * 1024, so any of those
        suffixed values raised ValueError and the method returned None
        - a user who typed "1.5M" got no limit at all, silently."""
        choice = self.speed_limit_combo.currentText()
        if choice == "Unlimited":
            return None
        if choice == "Custom":
            return parse_speed(self.custom_speed_edit.text())
        return SPEED_LIMIT_MAP.get(choice)

    # ------------------------------------------------------------------
    # Wiring to QueueManager signals
    # ------------------------------------------------------------------

    def _wire_manager(self) -> None:
        m = self.manager
        m.item_added.connect(self._on_item_added)
        m.item_changed.connect(self._on_item_changed)
        m.item_removed.connect(self._on_item_removed)
        m.group_added.connect(self._on_group_added)
        m.group_changed.connect(self._on_group_changed)
        m.group_removed.connect(self._on_group_removed)
        m.queue_reordered.connect(self._on_queue_reordered)
        m.summary_changed.connect(self._refresh_summary)
        m.summary_changed.connect(self._refresh_content_state)
        m.overall_progress_changed.connect(self._refresh_overall_progress)
        # The hold flag can flip without any item changing state (Pause
        # All with nothing active), so summary_changed alone doesn't
        # cover every case where the summary label needs to redraw.
        m.queue_paused_changed.connect(lambda _paused: self._refresh_summary())
        self._refresh_content_state()

    # ------------------------------------------------------------------
    # View switching
    # ------------------------------------------------------------------

    def _switch_view(self, mode: str) -> None:
        if mode == self._view_mode:
            return
        self._view_mode = mode
        self.cards_view_btn.setChecked(mode == self.VIEW_CARDS)
        self.table_view_btn.setChecked(mode == self.VIEW_TABLE)
        self._refresh_content_state()
        # Sync the tree's selection to whatever was selected in cards
        # (or vice versa) so the detail panel keeps showing the same item.
        if self._selected_item_id:
            row = self._tree_items.get(self._selected_item_id)
            if row is not None:
                self.tree.setCurrentItem(row)

    def _refresh_content_state(self) -> None:
        if not self.manager.queue_items:
            self.empty_state.title_label.setText(tr("Your queue is empty", "QueueWidget"))
            self.empty_state.hint_label.setText(
                tr("Add a link on the Download page to start a download.", "QueueWidget")
            )
            self.empty_state.action_button.setVisible(False)
            self.content_stack.setCurrentWidget(self.empty_state)
            return

        has_visible = self._has_visible_items()
        if has_visible:
            if self._view_mode == self.VIEW_CARDS:
                self.content_stack.setCurrentWidget(self.cards_scroll)
            else:
                self.content_stack.setCurrentWidget(self.tree)
        else:
            self.empty_state.title_label.setText(tr("No matching downloads", "QueueWidget"))
            self.empty_state.hint_label.setText(tr("Try changing your filter.", "QueueWidget"))
            self.empty_state.action_button.setVisible(True)
            self.content_stack.setCurrentWidget(self.empty_state)

    def _has_visible_items(self) -> bool:
        if self._view_mode == self.VIEW_CARDS:
            return any(not c.isHidden() for c in self._cards.values())
        return any(not r.isHidden() for r in self._tree_items.values())
