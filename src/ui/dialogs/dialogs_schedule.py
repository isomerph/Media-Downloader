"""Bandwidth schedule, site profiles and subtitle language dialogs.

Split out of dialogs_basic.py; everything here is still importable from dialogs_basic."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    COMMON_LANGUAGES,
    LANGUAGE_NAMES,
    format_days,
    is_hhmm,
    load_download_profiles,
    parse_days,
    tr,
)
from core.utils import (
    normalize_host_rule,
    parse_language_list,
)
from ui.dialogs.dialogs_common import _muted


class BandwidthScheduleDialog(QDialog):
    """Phase 5 items 1-2 + S2: edit time-of-day speed schedules and
    per-site speed overrides.

    Two tabs:
      * **Time-based** — Start / End / Limit rows. The first matching
        range wins; a range whose end is before its start wraps midnight
        (22:00 to 06:00 covers 10pm-6am). Empty schedule = manual limit.
      * **Per-site** — Hostname / Limit rows. A blank Limit inherits
        the schedule / manual limit; `0` means "unlimited for this
        host". More specific hostnames win (music.youtube.com beats
        youtube.com).

    A schedule or per-site change takes effect on the NEXT download
    that starts; a running download keeps the limit it began with.
    Documented here rather than silently surprising users who change a
    limit at 21:59 and expect a running 10-hour download to throttle.
    """

    def __init__(
        self,
        schedules: list,
        per_site_limits: dict | None = None,
        parent: QWidget | None = None,
        per_site_request_delays: dict | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Bandwidth schedule", "Dialogs"))
        self.resize(820, 540)

        self._schedules = [dict(s) for s in (schedules or []) if isinstance(s, dict)]
        self._per_site_limits = dict(per_site_limits or {})
        # #17: per-site request delay. Same table rows as the speed
        # limits but a different column; the two dicts may not have
        # the same key set (a host may have only one of the two).
        self._per_site_request_delays = dict(per_site_request_delays or {})

        layout = QVBoxLayout(self)
        self._tabs = QTabWidget()
        self._tabs.addTab(
            self._build_schedule_tab(),
            tr("Time-based", "Dialogs"),
        )
        self._tabs.addTab(
            self._build_per_site_tab(),
            tr("Per-site", "Dialogs"),
        )
        layout.addWidget(self._tabs, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("Cancel", "Dialogs"))
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = QPushButton(tr("Save", "Dialogs"))
        save.setProperty("variant", "accent")
        save.clicked.connect(self._save)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Time-based tab
    # ------------------------------------------------------------------

    def _build_schedule_tab(self) -> QWidget:
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)
        tab_layout.addWidget(
            _muted(
                tr(
                    "Throttle downloads to a different speed limit during specific "
                    "time ranges. The first matching range wins. A range whose end "
                    "time is earlier than its start wraps midnight (e.g. 22:00 to "
                    "06:00 covers 10pm through 6am). A schedule change takes effect "
                    "on the next download that starts. Leave the list empty to "
                    "always use the manual speed limit.",
                    "Dialogs",
                )
            )
        )
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("Start (HH:MM)", "Dialogs"),
                tr("End (HH:MM)", "Dialogs"),
                tr("Limit (KB/s, 0 = unlimited)", "Dialogs"),
                tr("Days (e.g. Mon-Fri; empty = every day)", "Dialogs"),
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        tab_layout.addWidget(self.table, 1)
        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add rule", "Dialogs"))
        add_btn.clicked.connect(self._add_rule)
        btn_row.addWidget(add_btn)
        remove_btn = QPushButton(tr("Remove selected", "Dialogs"))
        remove_btn.clicked.connect(self._remove_selected)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch(1)
        tab_layout.addLayout(btn_row)
        self._refresh_table()
        return tab

    def _refresh_table(self) -> None:
        self.table.setRowCount(len(self._schedules))
        for row, sched in enumerate(self._schedules):
            self.table.setItem(row, 0, QTableWidgetItem(sched.get("start", "")))
            self.table.setItem(row, 1, QTableWidgetItem(sched.get("end", "")))
            self.table.setItem(row, 2, QTableWidgetItem(str(sched.get("limit_kbps", 0))))
            days = sched.get("days", "")
            self.table.setItem(row, 3, QTableWidgetItem(days if isinstance(days, str) else format_days(days)))

    def _harvest_schedule_table(self) -> None:
        """Copy what is typed in the table back into the list, so adding or removing a row never throws edits away."""
        rows = []
        for row in range(self.table.rowCount()):
            cells = [(self.table.item(row, c).text() if self.table.item(row, c) else "").strip() for c in range(4)]
            rows.append({"start": cells[0], "end": cells[1], "limit_kbps": cells[2], "days": cells[3]})
        self._schedules = rows

    def _harvest_site_table(self) -> None:
        limits, delays = {}, {}
        for row in range(self.site_table.rowCount()):
            cells = [
                (self.site_table.item(row, c).text() if self.site_table.item(row, c) else "").strip() for c in range(3)
            ]
            host = normalize_host_rule(cells[0]) if cells[0] else None
            if not host:
                continue
            limits[host] = cells[1] or None
            delays[host] = cells[2] or None
        self._per_site_limits, self._per_site_request_delays = limits, delays

    def _add_rule(self) -> None:
        self._harvest_schedule_table()
        self._schedules.append({"start": "22:00", "end": "06:00", "limit_kbps": 500})
        self._refresh_table()

    def _remove_selected(self) -> None:
        self._harvest_schedule_table()
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            if 0 <= row < len(self._schedules):
                del self._schedules[row]
        self._refresh_table()

    # ------------------------------------------------------------------
    # Per-site tab
    # ------------------------------------------------------------------

    def _build_per_site_tab(self) -> QWidget:
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)
        tab_layout.addWidget(
            _muted(
                tr(
                    "Override the speed limit and/or per-request delay for specific "
                    "hosts. More specific hostnames win (music.youtube.com beats "
                    "youtube.com). Speed limit: blank = use the schedule or manual "
                    "limit, 0 = unlimited for this host. Request delay (#17): blank "
                    "= use the global request pacing, a number = sleep that many ms "
                    "between individual HTTP requests to this host (0 = explicitly "
                    "no delay for this host). Changes apply to downloads that start "
                    "after saving - running downloads keep their current limits.",
                    "Dialogs",
                )
            )
        )
        self.site_table = QTableWidget(0, 3)
        self.site_table.setHorizontalHeaderLabels(
            [
                tr("Hostname", "Dialogs"),
                tr("Speed limit (KB/s)", "Dialogs"),
                tr("Request delay (ms)", "Dialogs"),
            ]
        )
        for col in range(3):
            self.site_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Stretch)
        self.site_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.site_table.setAlternatingRowColors(True)
        tab_layout.addWidget(self.site_table, 1)
        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add host", "Dialogs"))
        add_btn.clicked.connect(self._add_site)
        btn_row.addWidget(add_btn)
        remove_btn = QPushButton(tr("Remove selected", "Dialogs"))
        remove_btn.clicked.connect(self._remove_site)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch(1)
        tab_layout.addLayout(btn_row)
        self._refresh_site_table()
        return tab

    def _refresh_site_table(self) -> None:
        # #17: the union of the two dicts, so a host with only a
        # request delay (no speed limit) still appears, and a host
        # with only a speed limit still appears.
        hosts = sorted(set(self._per_site_limits) | set(self._per_site_request_delays))
        self.site_table.setRowCount(len(hosts))
        for row, host in enumerate(hosts):
            self.site_table.setItem(row, 0, QTableWidgetItem(host))
            limit = self._per_site_limits.get(host)
            self.site_table.setItem(
                row,
                1,
                QTableWidgetItem("" if limit is None else str(limit)),
            )
            delay = self._per_site_request_delays.get(host)
            self.site_table.setItem(
                row,
                2,
                QTableWidgetItem("" if delay is None else str(delay)),
            )

    def _add_site(self) -> None:
        host, ok = QInputDialog.getText(
            self,
            tr("Add host", "Dialogs"),
            tr("Hostname (e.g. youtube.com):", "Dialogs"),
        )
        host = normalize_host_rule(host or "")  # also accepts a pasted link; leaves just the host
        if not ok or not host:
            return
        self._harvest_site_table()
        # #17: add the host with both fields "not set" - the user
        # fills whichever cell they want in the table. A None here
        # means the same thing the stored value does: "no override
        # for this dimension, use the schedule / global default".
        if host not in self._per_site_limits:
            self._per_site_limits[host] = None
        if host not in self._per_site_request_delays:
            self._per_site_request_delays[host] = None
        self._refresh_site_table()

    def _remove_site(self) -> None:
        self._harvest_site_table()
        rows = sorted(
            {index.row() for index in self.site_table.selectedIndexes()},
            reverse=True,
        )
        for row in rows:
            if 0 <= row < self.site_table.rowCount():
                item = self.site_table.item(row, 0)
                if item is not None:
                    # #17: remove the host from BOTH dicts so a row
                    # can't leave orphan data in the request-delay
                    # dict while its speed-limit entry is gone.
                    host = normalize_host_rule(item.text()) or item.text()
                    self._per_site_limits.pop(host, None)
                    self._per_site_request_delays.pop(host, None)
        self._refresh_site_table()

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------

    def _save(self) -> None:

        # -- Validate time-based tab -------------------------------------
        result_schedules = []
        for row in range(self.table.rowCount()):
            start_item = self.table.item(row, 0)
            end_item = self.table.item(row, 1)
            limit_item = self.table.item(row, 2)
            start = (start_item.text() if start_item else "").strip()
            end = (end_item.text() if end_item else "").strip()
            limit_text = (limit_item.text() if limit_item else "0").strip()
            if not is_hhmm(start) or not is_hhmm(end):
                QMessageBox.warning(
                    self,
                    tr("Bandwidth schedule", "Dialogs"),
                    tr("Time-based row {row}: times must be HH:MM (24-hour).", "Dialogs").format(row=row + 1),
                )
                return
            try:
                kbps = int(limit_text or "0")
            except ValueError:
                QMessageBox.warning(
                    self,
                    tr("Bandwidth schedule", "Dialogs"),
                    tr("Time-based row {row}: limit must be a whole number.", "Dialogs").format(row=row + 1),
                )
                return
            if kbps < 0:
                QMessageBox.warning(
                    self,
                    tr("Bandwidth schedule", "Dialogs"),
                    tr("Time-based row {row}: limit must be zero or greater.", "Dialogs").format(row=row + 1),
                )
                return
            days_item = self.table.item(row, 3)
            days = parse_days((days_item.text() if days_item else "").strip())
            if days is None:
                box = QMessageBox(
                    QMessageBox.Warning,
                    tr("Bandwidth schedule", "Dialogs"),
                    tr(
                        "Time-based row {row}: days must look like Mon-Fri or Sat, Sun (or be empty for every day).",
                        "Dialogs",
                    ).format(row=row + 1),
                    parent=self,
                )
                box.setTextFormat(Qt.PlainText)
                box.exec()
                return
            result_schedules.append({"start": start, "end": end, "limit_kbps": kbps, "days": days})

        # -- Validate per-site tab ---------------------------------------
        result_limits = {}
        result_delays = {}
        for row in range(self.site_table.rowCount()):
            host_item = self.site_table.item(row, 0)
            limit_item = self.site_table.item(row, 1)
            delay_item = self.site_table.item(row, 2)
            host = (host_item.text() if host_item else "").strip().lower()
            if not host:
                continue
            host = host.removeprefix("www.").rstrip(".")
            if not host:
                continue
            limit_text = (limit_item.text() if limit_item else "").strip()
            if limit_text:
                try:
                    kbps = int(limit_text)
                except ValueError:
                    QMessageBox.warning(
                        self,
                        tr("Bandwidth schedule", "Dialogs"),
                        tr(
                            "Per-site row {row}: speed limit must be a whole number (or blank to inherit).", "Dialogs"
                        ).format(row=row + 1),
                    )
                    return
                if kbps < 0:
                    QMessageBox.warning(
                        self,
                        tr("Bandwidth schedule", "Dialogs"),
                        tr("Per-site row {row}: speed limit must be zero or greater.", "Dialogs").format(row=row + 1),
                    )
                    return
                result_limits[host] = kbps
            delay_text = (delay_item.text() if delay_item else "").strip()
            if delay_text:
                try:
                    delay_ms = int(delay_text)
                except ValueError:
                    QMessageBox.warning(
                        self,
                        tr("Bandwidth schedule", "Dialogs"),
                        tr(
                            "Per-site row {row}: request delay must be a "
                            "whole number of milliseconds (or blank to "
                            "use the global pacing).",
                            "Dialogs",
                        ).format(row=row + 1),
                    )
                    return
                if delay_ms < 0:
                    QMessageBox.warning(
                        self,
                        tr("Bandwidth schedule", "Dialogs"),
                        tr("Per-site row {row}: request delay must be zero or greater.", "Dialogs").format(row=row + 1),
                    )
                    return
                result_delays[host] = delay_ms

        self._schedules = result_schedules
        self._per_site_limits = result_limits
        self._per_site_request_delays = result_delays
        self.accept()

    def result_schedules(self) -> list:
        return list(self._schedules)

    def result_per_site_limits(self) -> dict:
        return dict(self._per_site_limits)

    def result_per_site_request_delay(self) -> dict:
        return dict(self._per_site_request_delays)


class SiteProfilesDialog(QDialog):
    """Item 50: manage hostname -> download profile mappings.

    A site profile is applied automatically when a URL from its host
    is queued, so a user can, e.g., set "archive MKV + subtitles" as
    the default for youtube.com and "phone MP4" for tiktok.com without
    changing the panel every time.

    The dialog is deliberately simple: it edits the raw mapping. The
    "Default for site..." button on the Download page saves the
    currently-selected profile for the currently-selected link's host
    without opening this dialog - this one is for reviewing or
    cleaning up entries later.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Site Profiles", "Dialogs"))
        self.resize(560, 420)

        # Item 50 lives in site_profiles.py; imported here so
        # constants.SITE_PROFILES_PATH is only read when the dialog
        # actually opens (matches the pattern used by CookieProfilesDialog).
        from core.base import load_site_profiles, save_site_profiles

        self._load = load_site_profiles
        self._save = save_site_profiles
        self.profiles = self._load()

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                tr(
                    "When a link from one of these hosts is queued, its profile's "
                    "settings are applied to that download. Hostnames match "
                    'subdomains automatically (a "youtube.com" entry also '
                    'matches "www.youtube.com" and "music.youtube.com").',
                    "Dialogs",
                )
            )
        )

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)

        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add...", "Dialogs"))
        add_btn.clicked.connect(self._add)
        btn_row.addWidget(add_btn)
        remove_btn = QPushButton(tr("Remove", "Dialogs"))
        remove_btn.setProperty("variant", "danger")
        remove_btn.clicked.connect(self._remove_selected)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("Close", "Dialogs"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._refresh_list()
        self.finished.connect(self.deleteLater)

    def _refresh_list(self) -> None:
        from core.base import BUILTIN_DOWNLOAD_PROFILES

        self.list_widget.clear()
        user_profiles = {p["id"]: p["name"] for p in load_download_profiles()}
        for host in sorted(self.profiles.keys()):
            profile_id = self.profiles[host]
            if profile_id.startswith("builtin:"):
                builtin = BUILTIN_DOWNLOAD_PROFILES.get(profile_id.split(":", 1)[1])
                profile_name = builtin["name"] if builtin else f"(missing built-in {profile_id})"
            else:
                profile_name = user_profiles.get(profile_id, f"(missing profile {profile_id})")
            item = QListWidgetItem(f"{host}  \u2192  {profile_name}")
            item.setData(Qt.UserRole, host)
            self.list_widget.addItem(item)

    def _add(self) -> None:
        from core.base import BUILTIN_DOWNLOAD_PROFILES

        host, ok = QInputDialog.getText(
            self,
            tr("Add Site Profile", "Dialogs"),
            tr("Hostname (e.g. youtube.com):", "Dialogs"),
        )
        host = normalize_host_rule(host or "")  # also accepts a pasted link; leaves just the host
        if not ok or not host:
            return
        choices = []
        for pid, profile in BUILTIN_DOWNLOAD_PROFILES.items():
            choices.append((f"{profile['name']} (built-in)", f"builtin:{pid}"))
        for profile in load_download_profiles():
            choices.append((profile["name"], profile["id"]))
        if not choices:
            QMessageBox.information(
                self,
                tr("Add Site Profile", "Dialogs"),
                tr(
                    "No download profiles exist yet. Save one from the "
                    'Download page\'s "Save profile..." button first.',
                    "Dialogs",
                ),
            )
            return
        labels = [c[0] for c in choices]
        label, ok = QInputDialog.getItem(
            self,
            tr("Add Site Profile", "Dialogs"),
            tr("Profile for {host}:", "Dialogs").format(host=host),
            labels,
            0,
            False,
        )
        if not ok:
            return
        idx = labels.index(label)
        self.profiles[host] = choices[idx][1]
        self._save(self.profiles)
        self._refresh_list()

    def _remove_selected(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            return
        host = item.data(Qt.UserRole)
        if host in self.profiles:
            del self.profiles[host]
            self._save(self.profiles)
            self._refresh_list()


class SubtitleLanguagesDialog(QDialog):
    """Checklist picker for subtitle languages, so picking several doesn't
    mean typing "en,es,fr" by hand. Anything already in the current
    selection that isn't in COMMON_LANGUAGES (a rarer code, or one of
    yt-dlp's patterns like "en.*") is kept in the free-text box below the
    list rather than silently dropped, and whatever is typed there is
    merged back into the result."""

    def __init__(self, selected: list, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Subtitle languages", "Dialogs"))
        self.resize(380, 540)

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                tr(
                    "Tick every language you want subtitles for. Whether auto-generated "
                    "captions are included is a separate option in Options.",
                    "Dialogs",
                )
            )
        )

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(tr("Filter languages...", "Dialogs"))
        self.filter_edit.setAccessibleName(tr("Filter languages", "Dialogs"))
        self.filter_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter_edit)

        self.list = QListWidget()
        for code in COMMON_LANGUAGES:
            item = QListWidgetItem(f"{LANGUAGE_NAMES.get(code, code)}  ({code})")
            item.setData(Qt.UserRole, code)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if code in selected else Qt.Unchecked)
            self.list.addItem(item)
        layout.addWidget(self.list, 1)

        layout.addWidget(QLabel(tr("Other codes or patterns:", "Dialogs")))
        self.custom_edit = QLineEdit()
        self.custom_edit.setPlaceholderText(tr("e.g. zh-TW, en.*", "Dialogs"))
        self.custom_edit.setText(",".join(c for c in selected if c not in COMMON_LANGUAGES))
        layout.addWidget(self.custom_edit)

        buttons = QHBoxLayout()
        clear_btn = QPushButton(tr("Select none", "Dialogs"))
        clear_btn.setProperty("variant", "text")
        clear_btn.clicked.connect(self._select_none)
        buttons.addWidget(clear_btn)
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "Dialogs"))
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(cancel_btn)
        ok_btn = QPushButton(tr("OK", "Dialogs"))
        ok_btn.setProperty("variant", "accent")
        ok_btn.clicked.connect(self.accept)
        buttons.addWidget(ok_btn)
        layout.addLayout(buttons)
        self.finished.connect(self.deleteLater)

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _select_none(self) -> None:
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.Unchecked)
        self.custom_edit.clear()

    def selected_languages(self) -> list:
        """Ticked languages (in list order) followed by any extra codes
        typed in the free-text box; hidden-by-filter rows still count."""
        chosen = [
            self.list.item(i).data(Qt.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).checkState() == Qt.Checked
        ]
        for code in parse_language_list(self.custom_edit.text()):
            if code not in chosen:
                chosen.append(code)
        return chosen
