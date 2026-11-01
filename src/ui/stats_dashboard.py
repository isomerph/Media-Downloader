"""
Statistics dashboard: KPI cards, time-series charts, breakdowns, and
performance metrics, all derived on demand from the persisted download
history.

Replaces the old StatsDialog (which was little more than a text dump
plus a 40-point sparkline). Everything here is computed by
stats_analytics and rendered by stats_charts - this module just lays
out widgets and re-runs the aggregation when the range changes or the
underlying history is reloaded.
"""

from typing import Optional

from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from core.i18n import tr
from core.persistence import load_stats
import ui_kit
from status_widgets import CountUpLabel
from core.stats_analytics import (
    auto_series, by_format, by_website, by_website_bytes,
    entries_in_range, format_bytes_short, format_duration_short,
    format_speed_short, kpis, website_stats,
)
from stats_charts import (
    BarChart, HorizontalBarList, LineChart, StackedBarChart,
    _short_day_label, _short_month_label, _short_week_label,
)


def _section_title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "title")
    return lbl


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


def _ranges() -> list:
    """Range chips, built on demand.

    The tr() calls used to run at import time, which happened before
    the QApplication existed and before any QTranslator could be
    installed - so every language the user selected after startup
    still saw these four labels in whatever language was active when
    the module was first imported (usually the source language). The
    dashboard only builds them once, in _build_range_row, so making
    them a function costs nothing."""
    return [
        (tr("Last 7 days", "StatsDashboard"), 7),
        (tr("Last 30 days", "StatsDashboard"), 30),
        (tr("Last 90 days", "StatsDashboard"), 90),
        (tr("All time", "StatsDashboard"), None),
    ]


class KpiCard(QFrame):
    """One of the four prominent number cards across the top."""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.setProperty("kpiCard", True)
        self.setFrameShape(QFrame.NoFrame)
        self.setMinimumHeight(88)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(2)

        self.value_label = CountUpLabel("-")
        self.value_label.setProperty("role", "header")
        layout.addWidget(self.value_label)

        self.caption_label = QLabel(label)
        self.caption_label.setProperty("role", "muted")
        layout.addWidget(self.caption_label)

    def set_value(self, text: str) -> None:
        self.value_label.animate_to(text)


class StatisticsDashboard(QDialog):
    """The full statistics window. Opened from the Tools page's
    Statistics card and from the File menu's Statistics action."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Statistics", "StatsDashboard"))
        self.resize(1000, 740)
        self.setMinimumSize(720, 560)

        # The range buttons drive every aggregation below, so this is the
        # one bit of state the dashboard owns; everything else is derived.
        self._selected_days: Optional[int] = 30

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(10)

        outer.addWidget(self._build_header())
        outer.addWidget(self._build_range_row(), 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("pageRoot")
        scroll.setWidget(body)
        self._body_layout = QVBoxLayout(body)
        self._body_layout.setContentsMargins(0, 4, 0, 4)
        self._body_layout.setSpacing(14)

        self._build_kpi_row()
        self._build_downloads_over_time_section()
        self._build_success_failure_section()
        self._build_data_section()
        self._build_breakdown_section()
        self._build_performance_section()

        outer.addWidget(scroll, 1)

        # Buttons at the very bottom.
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        refresh_btn = QPushButton(tr("Refresh", "StatsDashboard"))
        refresh_btn.clicked.connect(self.refresh)
        btn_row.addWidget(refresh_btn)
        close_btn = QPushButton(tr("Close", "StatsDashboard"))
        close_btn.setProperty("variant", "accent")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        outer.addLayout(btn_row)

        # Repaint charts on theme change (they read the palette on
        # every paint, so a repaint is all that's needed).
        ui_kit.theme_changed().connect(self._repaint_charts)

        self.refresh()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build_header(self) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        heading = QLabel(tr("Statistics", "StatsDashboard"))
        heading.setProperty("role", "header")
        layout.addWidget(heading)
        layout.addWidget(_muted(tr(
            "Aggregated from your local download history. Every chart "
            "updates when you change the range below.", "StatsDashboard",
        )))
        return host

    def _build_range_row(self) -> QWidget:
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(QLabel(tr("Range:", "StatsDashboard")))

        self._range_group = QButtonGroup(self)
        self._range_group.setExclusive(True)
        self._range_buttons = []
        for label, days in _ranges():
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("variant", "tonal")
            btn.clicked.connect(lambda _checked=False, d=days: self._on_range_changed(d))
            self._range_group.addButton(btn)
            self._range_buttons.append(btn)
            layout.addWidget(btn)
        # Default selection: 30 days.
        self._range_buttons[1].setChecked(True)
        layout.addStretch(1)
        return host

    def _build_kpi_row(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)
        self._kpi_total = KpiCard(tr("Downloads", "StatsDashboard"))
        self._kpi_bytes = KpiCard(tr("Data downloaded", "StatsDashboard"))
        self._kpi_success = KpiCard(tr("Success rate", "StatsDashboard"))
        self._kpi_speed = KpiCard(tr("Average speed", "StatsDashboard"))
        for card in (self._kpi_total, self._kpi_bytes, self._kpi_success, self._kpi_speed):
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row.addWidget(card)
        self._body_layout.addLayout(row)

    def _build_downloads_over_time_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Downloads over time", "StatsDashboard"),
        ))
        self._downloads_chart = LineChart()
        self._downloads_chart.setMinimumHeight(220)
        self._body_layout.addWidget(self._downloads_chart)

    def _build_success_failure_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Success vs failure", "StatsDashboard"),
        ))
        self._success_chart = StackedBarChart()
        self._success_chart.setMinimumHeight(200)
        self._body_layout.addWidget(self._success_chart)

    def _build_data_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Data downloaded", "StatsDashboard"),
        ))
        self._data_chart = BarChart()
        self._data_chart.setMinimumHeight(200)
        self._body_layout.addWidget(self._data_chart)

    def _build_breakdown_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Breakdowns", "StatsDashboard"),
        ))
        row = QHBoxLayout()
        row.setSpacing(18)

        left_col = QVBoxLayout()
        left_col.addWidget(_muted(tr("Top websites by downloads", "StatsDashboard")))
        self._website_chart = HorizontalBarList()
        left_col.addWidget(self._website_chart)
        left_widget = QWidget()
        left_widget.setLayout(left_col)
        row.addWidget(left_widget, 1)

        right_col = QVBoxLayout()
        right_col.addWidget(_muted(tr("Top formats (successful downloads)", "StatsDashboard")))
        self._format_chart = HorizontalBarList()
        right_col.addWidget(self._format_chart)
        right_widget = QWidget()
        right_widget.setLayout(right_col)
        row.addWidget(right_widget, 1)

        self._body_layout.addLayout(row)

        self._body_layout.addWidget(_muted(tr("Top websites by total data", "StatsDashboard")))
        self._bytes_by_site_chart = HorizontalBarList()
        self._body_layout.addWidget(self._bytes_by_site_chart)

    def _build_performance_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Performance", "StatsDashboard"),
        ))

        row = QHBoxLayout()
        row.setSpacing(12)
        self._perf_avg_duration = KpiCard(tr("Average processing time", "StatsDashboard"))
        self._perf_avg_size = KpiCard(tr("Average file size", "StatsDashboard"))
        self._perf_total_time = KpiCard(tr("Total time spent", "StatsDashboard"))
        for card in (self._perf_avg_duration, self._perf_avg_size, self._perf_total_time):
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row.addWidget(card)
        self._body_layout.addLayout(row)

        self._body_layout.addWidget(_muted(tr("Per-website performance", "StatsDashboard")))
        self._perf_site_chart = HorizontalBarList()
        self._body_layout.addWidget(self._perf_site_chart)

    # ------------------------------------------------------------------
    # State change + refresh
    # ------------------------------------------------------------------

    def _on_range_changed(self, days: Optional[int]) -> None:
        self._selected_days = days
        self.refresh()

    def _repaint_charts(self, *_args) -> None:
        for chart in (
            self._downloads_chart, self._success_chart,
            self._data_chart, self._website_chart,
            self._format_chart, self._bytes_by_site_chart,
            self._perf_site_chart,
        ):
            chart.update()

    def refresh(self) -> None:
        """Reload the stats file and re-aggregate everything."""
        stats = load_stats()
        entries = stats.get("history") or []
        windowed = entries_in_range(entries, self._selected_days)

        self._refresh_kpis(windowed)
        self._refresh_downloads_chart(windowed)
        self._refresh_success_chart(windowed)
        self._refresh_data_chart(windowed)
        self._refresh_breakdowns(windowed)
        self._refresh_performance(windowed)

    def _refresh_kpis(self, entries: list) -> None:
        from core.utils import format_count_localized
        k = kpis(entries)
        self._kpi_total.set_value(format_count_localized(k["total"]))
        self._kpi_bytes.set_value(format_bytes_short(k["total_bytes"]))
        if k["total"]:
            self._kpi_success.set_value(f"{k['success_rate']:.0f}%")
        else:
            self._kpi_success.set_value("-")
        self._kpi_speed.set_value(format_speed_short(k["avg_speed"]))

    def _refresh_downloads_chart(self, entries: list) -> None:
        granularity, series = auto_series(entries, self._selected_days)
        # The series builder already fills in empty buckets, so a range
        # with no downloads still shows a valid axis.
        points = [(key, bucket["count"]) for key, bucket in series]
        self._downloads_chart.set_data(points, self._label_formatter(granularity))

    def _refresh_success_chart(self, entries: list) -> None:
        granularity, series = auto_series(entries, self._selected_days)
        self._success_chart.set_data(series, self._label_formatter(granularity))

    def _refresh_data_chart(self, entries: list) -> None:
        granularity, series = auto_series(entries, self._selected_days)
        points = [(key, bucket["bytes"]) for key, bucket in series]
        self._data_chart.set_data(
            points, self._label_formatter(granularity), bar_color="accent",
        )

    def _refresh_breakdowns(self, entries: list) -> None:
        self._website_chart.set_data(
            by_website(entries, limit=10),
            value_formatter=lambda v: f"{int(v)}",
            bar_color="accent",
            empty_message=tr("No downloads in this range.", "StatsDashboard"),
        )
        self._format_chart.set_data(
            by_format(entries, limit=10),
            value_formatter=lambda v: f"{int(v)}",
            bar_color="success",
            empty_message=tr("No successful downloads in this range.", "StatsDashboard"),
        )
        self._bytes_by_site_chart.set_data(
            by_website_bytes(entries, limit=10),
            value_formatter=format_bytes_short,
            bar_color="tertiary",
            empty_message=tr("No data downloaded in this range.", "StatsDashboard"),
        )

    def _refresh_performance(self, entries: list) -> None:
        k = kpis(entries)
        self._perf_avg_duration.set_value(format_duration_short(k["avg_duration"]))
        self._perf_avg_size.set_value(format_bytes_short(k["avg_size"]))
        self._perf_total_time.set_value(format_duration_short(k["total_time"]))

        rows = website_stats(entries, limit=8)
        # Show each website as count + avg speed in a single label row.
        self._perf_site_chart.set_data(
            [(row["website"], row["avg_speed"]) for row in rows if row["avg_speed"] > 0],
            value_formatter=format_speed_short,
            bar_color="accent",
            empty_message=tr(
                "No per-website timing information yet.", "StatsDashboard",
            ),
        )

    @staticmethod
    def _label_formatter(granularity: str):
        if granularity == "day":
            return _short_day_label
        if granularity == "week":
            return _short_week_label
        return _short_month_label