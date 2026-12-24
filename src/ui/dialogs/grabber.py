"""Site grabber dialog: scan a web page, filter its links, tick the files, send them to the link box."""

from __future__ import annotations

import threading

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.base import tr
from core.net import grabber as G
from core.net import grabber_projects as GP
from core.utils import FILE_KIND_LABELS, format_size
from ui.toolkit import kit as ui_kit

SORT_ROLE = Qt.UserRole + 5


class _SortItem(QTableWidgetItem):
    """Sorts by its SORT_ROLE value (a size in bytes, say) instead of by its text."""

    def __lt__(self, other) -> bool:
        mine, theirs = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if mine is not None and theirs is not None:
            return mine < theirs
        return super().__lt__(other)


class SiteGrabberDialog(QDialog):
    scanned = Signal(object, str)  # (links or None, error text)
    size_found = Signal(str, object)  # (address, size)
    sign_in_needed = Signal(str)  # host that answered 401
    crawl_progress = Signal(int, str)  # (pages read so far, the page just read)

    def __init__(self, start_url: str = "", options: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Grab links from a page", "SiteGrabber"))
        self.resize(980, 640)
        self._options = dict(options or {})
        self._links: list[G.GrabbedLink] = []
        self._shown: list[G.GrabbedLink] = []
        self._checked: set = set()
        self._kind_boxes: dict[str, QCheckBox] = {}
        self._stop = threading.Event()
        self._scanning = False
        self._rebuilding = False
        self._probed: set = set()  # addresses whose size was already asked for
        self._probe_total = 0
        self._probe_done = 0
        self._pending_sizes: dict[str, object] = {}
        self._icons: dict[tuple, QIcon] = {}
        self._crawl_report: G.CrawlReport | None = None
        self._project_id: int | None = None  # the saved project this scan belongs to
        self._scanned_fresh = False
        self._asked_sign_in = ""

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                tr(
                    "Enter a web page. The files it links to are listed below; tick the ones you want. "
                    "Choose how many pages deep to follow links below. Tick 'Run the page's scripts' for pages that build their links with JavaScript.",
                    "SiteGrabber",
                )
            )
        )
        top = QHBoxLayout()
        self.url_edit = QLineEdit(start_url)
        self.url_edit.setPlaceholderText("https://example.com/downloads/")
        self.url_edit.setAccessibleName(tr("Page address", "SiteGrabber"))
        self.url_edit.returnPressed.connect(self.scan)
        top.addWidget(self.url_edit, 1)
        self.scan_btn = QPushButton(tr("Scan page", "SiteGrabber"))
        self.scan_btn.setProperty("variant", "tonal")
        self.scan_btn.clicked.connect(self.scan)
        top.addWidget(self.scan_btn)
        layout.addLayout(top)

        projects = QHBoxLayout()
        projects.addWidget(QLabel(tr("Saved projects:", "SiteGrabber")))
        self.project_combo = QComboBox()
        self.project_combo.setAccessibleName(tr("Saved projects", "SiteGrabber"))
        projects.addWidget(self.project_combo, 1)
        self.project_open_btn = QPushButton(tr("Open", "SiteGrabber"))
        self.project_open_btn.setToolTip(
            tr("Restore the address, the settings and the links found last time. Nothing is downloaded.", "SiteGrabber")
        )
        self.project_open_btn.clicked.connect(self.open_project)
        self.project_rerun_btn = QPushButton(tr("Rerun", "SiteGrabber"))
        self.project_rerun_btn.setToolTip(
            tr("Open the project and scan it again, then show what is new or gone.", "SiteGrabber")
        )
        self.project_rerun_btn.clicked.connect(self.rerun_project)
        self.project_save_btn = QPushButton(tr("Save as project", "SiteGrabber"))
        self.project_save_btn.setToolTip(
            tr(
                "Keep this address, these settings and the links found. Sign-in details are never saved here.",
                "SiteGrabber",
            )
        )
        self.project_save_btn.clicked.connect(self.save_project)
        self.project_delete_btn = QPushButton(tr("Delete", "SiteGrabber"))
        self.project_delete_btn.clicked.connect(self.delete_project)
        for button in (self.project_open_btn, self.project_rerun_btn, self.project_save_btn, self.project_delete_btn):
            projects.addWidget(button)
        layout.addLayout(projects)
        self._reload_projects()

        crawl = QHBoxLayout()
        crawl.addWidget(QLabel(tr("Follow links:", "SiteGrabber")))
        self.depth_combo = QComboBox()
        self.depth_combo.setAccessibleName(tr("How many pages deep to follow links", "SiteGrabber"))
        for value, label in (
            (1, tr("This page only", "SiteGrabber")),
            (2, tr("One page deeper", "SiteGrabber")),
            (3, tr("Two pages deeper", "SiteGrabber")),
        ):
            self.depth_combo.addItem(label, value)
        crawl.addWidget(self.depth_combo)
        crawl.addWidget(QLabel(tr("Most pages:", "SiteGrabber")))
        self.max_pages_spin = QSpinBox()
        self.max_pages_spin.setRange(1, G.MAX_CRAWL_PAGES)
        self.max_pages_spin.setValue(50)
        self.max_pages_spin.setAccessibleName(tr("Most pages to read", "SiteGrabber"))
        crawl.addWidget(self.max_pages_spin)
        self.crawl_same_host = QCheckBox(tr("Stay on this site", "SiteGrabber"))
        self.crawl_same_host.setChecked(True)
        self.crawl_under_path = QCheckBox(tr("Stay below this folder", "SiteGrabber"))
        self.crawl_robots = QCheckBox(tr("Follow robots.txt", "SiteGrabber"))
        self.crawl_robots.setChecked(True)
        self.crawl_robots.setToolTip(
            tr(
                "Skip pages the site asks automated tools not to read. Leave this on unless the site is yours.",
                "SiteGrabber",
            )
        )
        self.render_check = QCheckBox(tr("Run the page's scripts", "SiteGrabber"))
        self.render_check.setToolTip(
            tr(
                "Opens each page in a hidden Edge or Chrome window so links built by JavaScript show up. "
                "Slower. Nothing is downloaded or installed; it uses the browser you already have, with no sign-ins.",
                "SiteGrabber",
            )
        )
        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, G.MAX_CRAWL_WORKERS)
        self.workers_spin.setValue(1)
        self.workers_spin.setPrefix(tr("Pages at once: ", "SiteGrabber"))
        self.workers_spin.setToolTip(
            tr("How many pages are read at the same time. Higher is faster but harder on the site.", "SiteGrabber")
        )
        self.workers_spin.setAccessibleName(tr("Pages read at once", "SiteGrabber"))
        crawl.addWidget(self.workers_spin)
        for box in (self.crawl_same_host, self.crawl_under_path, self.crawl_robots, self.render_check):
            crawl.addWidget(box)
        crawl.addStretch(1)
        layout.addLayout(crawl)

        self.kinds_row = QHBoxLayout()
        self.kinds_row.addWidget(QLabel(tr("Show:", "SiteGrabber")))
        self.kinds_row.addStretch(1)
        layout.addLayout(self.kinds_row)

        filters = QHBoxLayout()
        self.ext_edit = QLineEdit()
        self.ext_edit.setPlaceholderText(tr("Extensions, e.g. zip, pdf", "SiteGrabber"))
        self.ext_edit.setAccessibleName(tr("File extensions to show", "SiteGrabber"))
        self.include_edit = QLineEdit()
        self.include_edit.setPlaceholderText(tr("Must match (regular expression)", "SiteGrabber"))
        self.include_edit.setAccessibleName(tr("Address or text must match", "SiteGrabber"))
        self.exclude_edit = QLineEdit()
        self.exclude_edit.setPlaceholderText(tr("Must not match", "SiteGrabber"))
        self.exclude_edit.setAccessibleName(tr("Address or text must not match", "SiteGrabber"))
        self.same_host_check = QCheckBox(tr("This site only", "SiteGrabber"))
        self.pages_check = QCheckBox(tr("Include links to pages", "SiteGrabber"))
        for widget in (self.ext_edit, self.include_edit, self.exclude_edit):
            widget.textChanged.connect(self._schedule_refresh)
            filters.addWidget(widget, 1)
        for box in (self.same_host_check, self.pages_check):
            box.toggled.connect(self._schedule_refresh)
            filters.addWidget(box)
        layout.addLayout(filters)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("File", "SiteGrabber"),
                tr("Type", "SiteGrabber"),
                tr("Size", "SiteGrabber"),
                tr("Address", "SiteGrabber"),
            ]
        )
        self.table.setAccessibleName(tr("Links found on the page", "SiteGrabber"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        self.all_btn = QPushButton(tr("Tick all shown", "SiteGrabber"))
        self.all_btn.clicked.connect(lambda: self._tick_shown(True))
        self.none_btn = QPushButton(tr("Untick all", "SiteGrabber"))
        self.none_btn.clicked.connect(self._untick_all)
        self.sizes_btn = QPushButton(tr("Get sizes", "SiteGrabber"))
        self.sizes_btn.setToolTip(tr("Ask each server how big its file is (up to 300 files).", "SiteGrabber"))
        self.sizes_btn.clicked.connect(self.fetch_sizes)
        for button in (self.all_btn, self.none_btn, self.sizes_btn):
            button.setProperty("variant", "text")
            bottom.addWidget(button)
        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        bottom.addWidget(self.status_label, 1)
        self.add_btn = QPushButton(tr("Add ticked links", "SiteGrabber"))
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setEnabled(False)
        self.add_btn.clicked.connect(self.accept)
        cancel = QPushButton(tr("Cancel", "SiteGrabber"))
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        bottom.addWidget(self.add_btn)
        layout.addLayout(bottom)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(150)
        self._refresh_timer.timeout.connect(self._refresh)
        self.scanned.connect(self._on_scanned)
        self.sign_in_needed.connect(self._on_sign_in_needed)
        self.size_found.connect(self._on_size)
        self.crawl_progress.connect(self._on_crawl_progress)
        self._set_status(tr("Enter an address and press Scan.", "SiteGrabber"))
        # Enter in a filter box must not "press" Scan page (that would reload the page and clear every tick).
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)

    def _emit(self, signal, *args) -> None:
        """Emit from a worker thread; the dialog may be gone by now."""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    # ----- scanning ------------------------------------------------------

    def scan(self) -> None:
        url = self.url_edit.text().strip()
        if self._scanning:
            self._set_status(tr("Still reading the page...", "SiteGrabber"))
            return
        if not url:
            return
        if "://" not in url:
            url = "https://" + url
            self.url_edit.setText(url)
        self._scanning = True
        self.scan_btn.setEnabled(False)
        self._set_status(tr("Reading the page...", "SiteGrabber"))
        options = dict(self._options)
        depth = int(self.depth_combo.currentData() or 1)
        max_pages = self.max_pages_spin.value()
        same_host = self.crawl_same_host.isChecked()
        under_path = self.crawl_under_path.isChecked()
        robots = self.crawl_robots.isChecked()
        render = self.render_check.isChecked()
        workers = self.workers_spin.value()
        if depth > 1:
            self.pages_check.setChecked(False)

        def progress(count: int, page: str) -> None:
            self._emit(self.crawl_progress, count, page)

        def work():
            try:
                links, report = G.crawl_site(
                    url,
                    options,
                    depth=depth,
                    max_pages=max_pages,
                    same_host_only=same_host,
                    stay_under_path=under_path,
                    respect_robots=robots,
                    should_stop=self._stop.is_set,
                    on_progress=progress,
                    render=render,
                    workers=workers,
                )
                self._crawl_report = report
                self._scanned_fresh = True
                if not self._stop.is_set():
                    self._emit(self.scanned, links, "")
            except G.GrabAuthRequired as exc:
                if not self._stop.is_set():
                    self._emit(self.sign_in_needed, exc.host)
            except G.GrabError as exc:
                if not self._stop.is_set():
                    self._emit(self.scanned, None, str(exc))
            except Exception as exc:  # noqa: BLE001
                if not self._stop.is_set():
                    self._emit(self.scanned, None, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_sign_in_needed(self, host: str) -> None:
        """A page answered 401: ask for a login once, keep it in the login store (never in a project), scan again."""
        self._scanning = False
        self.scan_btn.setEnabled(True)
        url = self.url_edit.text().strip()
        if not url.lower().startswith("https://") or not host:
            self._set_status(tr("The site asks for a sign-in. A saved login is only sent over https.", "SiteGrabber"))
            return
        if self._asked_sign_in == host:  # the saved login was refused: do not loop
            self._set_status(tr("The site refused the saved login for {host}.", "SiteGrabber").format(host=host))
            return
        user, ok = QInputDialog.getText(
            self, tr("Sign in", "SiteGrabber"), tr("User name for {host}:", "SiteGrabber").format(host=host)
        )
        if not ok or not user.strip():
            self._set_status(tr("The site asks for a sign-in.", "SiteGrabber"))
            return
        password, ok = QInputDialog.getText(
            self,
            tr("Sign in", "SiteGrabber"),
            tr("Password for {user}:", "SiteGrabber").format(user=user.strip()),
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return
        from core.net import logins

        try:
            logins.set_login(host, user.strip(), password)
        except OSError as exc:
            self._set_status(str(exc))
            return
        self._asked_sign_in = host
        self.scan()

    def _settings(self) -> dict:
        return {
            "depth": int(self.depth_combo.currentData() or 1),
            "max_pages": self.max_pages_spin.value(),
            "same_host_only": self.crawl_same_host.isChecked(),
            "stay_under_path": self.crawl_under_path.isChecked(),
            "respect_robots": self.crawl_robots.isChecked(),
            "render": self.render_check.isChecked(),
            "workers": self.workers_spin.value(),
        }

    def _reload_projects(self, select: int | None = None) -> None:
        try:
            projects = GP.list_projects()
        except Exception:  # noqa: BLE001 - a damaged database must not stop the grabber opening
            projects = []
        self.project_combo.clear()
        for project in projects:
            self.project_combo.addItem(f"{project.name}  ({project.url})", project.id)
        if select is not None:
            index = self.project_combo.findData(select)
            if index >= 0:
                self.project_combo.setCurrentIndex(index)
        has = self.project_combo.count() > 0
        self.project_open_btn.setEnabled(has)
        self.project_rerun_btn.setEnabled(has)
        self.project_delete_btn.setEnabled(has)

    def open_project(self) -> None:
        project_id = self.project_combo.currentData()
        if project_id is None or self._scanning:
            return
        try:
            project = GP.get_project(project_id)
            links = GP.load_results(project.id)
        except GP.ProjectError as exc:
            self._set_status(str(exc))
            self._reload_projects()
            return
        s = project.settings
        self.url_edit.setText(project.url)
        index = self.depth_combo.findData(s["depth"])
        if index >= 0:
            self.depth_combo.setCurrentIndex(index)
        self.max_pages_spin.setValue(s["max_pages"])
        self.crawl_same_host.setChecked(s["same_host_only"])
        self.crawl_under_path.setChecked(s["stay_under_path"])
        self.crawl_robots.setChecked(s["respect_robots"])
        self.render_check.setChecked(s["render"])
        self.workers_spin.setValue(s["workers"])
        self._project_id = project.id
        self._on_scanned(links, "")
        if links:
            self._set_status(
                tr("Restored %1 links saved last time. Scan page to check for changes.", "SiteGrabber").replace(
                    "%1", str(len(links))
                )
            )

    def rerun_project(self) -> None:
        self.open_project()
        if self._project_id is not None and not self._scanning:
            self.scan()

    def save_project(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            return
        try:
            if self._project_id is not None:
                GP.update_project(self._project_id, url=url, settings=self._settings())
                project_id = self._project_id
            else:
                name, ok = QInputDialog.getText(
                    self, tr("Save as project", "SiteGrabber"), tr("Name for this project:", "SiteGrabber"), text=url
                )
                if not ok:
                    return
                project_id = GP.create_project(name, url, self._settings()).id
                self._project_id = project_id
            if self._links:
                GP.save_results(project_id, self._links, self._crawl_report)
        except GP.ProjectError as exc:
            self._set_status(str(exc))
            return
        self._reload_projects(project_id)
        self._set_status(tr("Project saved.", "SiteGrabber"))

    def delete_project(self) -> None:
        project_id = self.project_combo.currentData()
        if project_id is None:
            return
        if (
            QMessageBox.question(
                self,
                tr("Delete project", "SiteGrabber"),
                tr("Delete this saved project and its links? Downloaded files are not touched.", "SiteGrabber"),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        GP.delete_project(project_id)
        if self._project_id == project_id:
            self._project_id = None
        self._reload_projects()

    def _on_scanned(self, links, error: str) -> None:
        self._asked_sign_in = ""
        self._scanning = False
        self.scan_btn.setEnabled(True)
        if links is None:
            self._links = []
            self._checked.clear()
            self._rebuild_kind_boxes()
            self._refresh()
            self._set_status(error or tr("Nothing was found.", "SiteGrabber"))
            return
        self._links = links
        if self._project_id is not None and self._crawl_report is not None and self._scanned_fresh:
            try:
                new, gone = GP.save_results(self._project_id, links, self._crawl_report)
                self._set_status(
                    tr("Project updated: %1 new, %2 gone.", "SiteGrabber")
                    .replace("%1", str(new))
                    .replace("%2", str(gone))
                )
            except GP.ProjectError:
                self._project_id = None
        self._scanned_fresh = False
        self._checked.clear()
        self._probed.clear()
        self._rebuild_kind_boxes()
        self._refresh()
        if not links:
            self._set_status(
                tr(
                    'The page has no links. If it builds its links with JavaScript, tick "Run the page\'s scripts" and scan again.',
                    "SiteGrabber",
                )
            )

    def _rebuild_kind_boxes(self) -> None:
        while self.kinds_row.count() > 2:
            item = self.kinds_row.takeAt(1)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)  # leave at once, so old and new boxes never show together
                widget.deleteLater()
        self._kind_boxes.clear()
        counts = G.kind_counts(self._links)
        for kind, count in counts.items():
            if kind == "page":
                continue
            label = tr(FILE_KIND_LABELS.get(kind, kind), "SiteGrabber")
            box = QCheckBox(f"{label} ({count})")
            box.setChecked(True)
            box.toggled.connect(self._schedule_refresh)
            self._kind_boxes[kind] = box
            self.kinds_row.insertWidget(self.kinds_row.count() - 1, box)

    # ----- filtering and the table ----------------------------------------

    def _schedule_refresh(self, *_args) -> None:
        self._refresh_timer.start()

    def _current_kinds(self) -> list[str]:
        kinds = [kind for kind, box in self._kind_boxes.items() if box.isChecked()]
        if self.pages_check.isChecked():
            kinds.append("page")
        return kinds

    def _refresh(self) -> None:
        try:
            shown = G.filter_links(
                self._links,
                kinds=self._current_kinds() or ["__none__"],
                extensions=self.ext_edit.text(),
                include=self.include_edit.text(),
                exclude=self.exclude_edit.text(),
                same_host_only=self.same_host_check.isChecked(),
                files_only=not self.pages_check.isChecked(),
            )
        except G.GrabError as exc:
            self._shown = []  # an invalid filter shows nothing, never the old rows
            self.table.setRowCount(0)
            self._update_status(show=False)
            self._set_status(str(exc))
            return
        self._shown = shown
        self._rebuilding = True
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(shown))
        dpr = float(self.devicePixelRatioF()) if hasattr(self, "devicePixelRatioF") else 1.0
        for row, link in enumerate(shown):
            name = _SortItem(link.name)
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            name.setCheckState(Qt.Checked if link.url in self._checked else Qt.Unchecked)
            name.setData(Qt.UserRole, link.url)
            name.setData(SORT_ROLE, link.name.lower())
            name.setToolTip(link.text or link.name)
            icon_kind = link.kind if link.kind != "page" else "other"
            icon = self._icons.get((icon_kind, dpr))
            if icon is None:
                icon = self._icons[(icon_kind, dpr)] = QIcon(ui_kit.file_kind_pixmap(icon_kind, 28, 20, dpr))
            name.setIcon(icon)
            self.table.setItem(row, 0, name)
            kind_text = (
                tr("Page", "SiteGrabber")
                if link.kind == "page"
                else tr(FILE_KIND_LABELS.get(link.kind, "File"), "SiteGrabber")
            )
            self.table.setItem(row, 1, _SortItem(kind_text))
            size = _SortItem(format_size(link.size) if link.size else "")
            size.setData(SORT_ROLE, link.size if link.size else -1)
            size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(row, 2, size)
            self.table.setItem(row, 3, _SortItem(link.url))
        self.table.setIconSize(QSize(28, 20))
        self.table.setSortingEnabled(True)
        self._rebuilding = False
        self._update_status()

    def _row_for(self, url: str) -> int:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == url:
                return row
        return -1

    def _on_item_changed(self, item) -> None:
        if self._rebuilding or item.column() != 0:
            return
        url = item.data(Qt.UserRole)
        if item.checkState() == Qt.Checked:
            self._checked.add(url)
        else:
            self._checked.discard(url)
        self._update_status()

    def _tick_shown(self, on: bool) -> None:
        self._rebuilding = True
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            item.setCheckState(Qt.Checked if on else Qt.Unchecked)
            (self._checked.add if on else self._checked.discard)(item.data(Qt.UserRole))
        self._rebuilding = False
        self._update_status()

    def _untick_all(self) -> None:
        self._checked.clear()
        self._tick_shown(False)

    def selected_urls(self) -> list[str]:
        """The ticked addresses in page order (including ones hidden by a filter since they were ticked)."""
        return [link.url for link in self._links if link.url in self._checked]

    def _update_status(self, show: bool = True) -> None:
        ticked = len(self.selected_urls())
        self.add_btn.setEnabled(ticked > 0)
        self.add_btn.setText(
            tr("Add {count} link(s)", "SiteGrabber").format(count=ticked)
            if ticked
            else tr("Add ticked links", "SiteGrabber")
        )
        if self._links and show:
            text = tr("{shown} of {total} links shown, {ticked} ticked.", "SiteGrabber").format(
                shown=len(self._shown), total=len(self._links), ticked=ticked
            )
            self._set_status(text + self._crawl_note())

    def _crawl_note(self) -> str:
        report = self._crawl_report
        if report is None or (report.pages_read <= 1 and not report.blocked_by_robots):
            return ""
        note = " " + tr("{n} pages read.", "SiteGrabber").format(n=report.pages_read)
        if report.pages_failed:
            note += " " + tr("{n} could not be opened.", "SiteGrabber").format(n=report.pages_failed)
        if report.blocked_by_robots:
            note += " " + tr("{n} skipped because the site asks tools not to read them.", "SiteGrabber").format(
                n=report.blocked_by_robots
            )
        if report.stopped_at_limit:
            note += " " + tr("Stopped at the page limit.", "SiteGrabber")
        return note

    def _on_crawl_progress(self, count: int, page: str) -> None:
        if self._scanning:
            self._set_status(tr("Read {n} page(s)... {page}", "SiteGrabber").format(n=count, page=page[:80]))

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    # ----- sizes ---------------------------------------------------------

    def fetch_sizes(self) -> None:
        targets = [
            l
            for l in self._shown
            if l.kind != "page"
            and l.size is None
            and l.url not in self._probed
            and l.url.lower().startswith(("http://", "https://"))
        ]
        if not targets:
            return
        self._probed.update(l.url for l in targets)  # a server that gives no size is not asked again
        self.sizes_btn.setEnabled(False)
        self._probe_total, self._probe_done = len(targets), 0
        self._pending_sizes.clear()
        self._set_status(tr("Getting sizes... {done}/{total}", "SiteGrabber").format(done=0, total=len(targets)))
        options = dict(self._options)
        stop = self._stop

        def work():
            G.probe_sizes(
                targets,
                options,
                on_each=lambda l: stop.is_set() or self._emit(self.size_found, l.url, l.size),
                should_stop=stop.is_set,
            )
            if not stop.is_set():
                self._emit(self.size_found, "", None)  # all done

        threading.Thread(target=work, daemon=True).start()

    def _show_size(self, url: str, size) -> None:
        row = self._row_for(url)
        if row >= 0:
            item = self.table.item(row, 2)
            if item is not None and size:
                item.setText(format_size(size))
                item.setData(SORT_ROLE, size)

    def _on_size(self, url: str, size) -> None:
        if not url:
            self.sizes_btn.setEnabled(True)
            for address, value in self._pending_sizes.items():  # held back while sorted by size
                self._show_size(address, value)
            self._pending_sizes.clear()
            self._update_status()
            return
        self._probe_done += 1
        if self.table.isSortingEnabled() and self.table.horizontalHeader().sortIndicatorSection() == 2:
            self._pending_sizes[url] = size  # each one would re-sort the table under the user's cursor
        else:
            self._show_size(url, size)
        self._set_status(
            tr("Getting sizes... {done}/{total}", "SiteGrabber").format(done=self._probe_done, total=self._probe_total)
        )

    # ----- closing -------------------------------------------------------

    def done(self, result: int) -> None:
        self._stop.set()
        super().done(result)
