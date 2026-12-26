"""Settings categories as a list on the left and one page on the right.

`SettingsCategories` keeps the small part of QTabWidget's interface the window already uses
(addTab, widget, count, currentIndex, setCurrentIndex, tabText, tabBar().setTabText), so the
search and "open this category" code did not change. It also marks categories whose values
differ from the defaults."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QBoxLayout,
    QListView,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.base import tr

# Which saved settings belong to which category (used for the "changed from the defaults" dot).
# Window geometry, last page, version stamps and other state the person never edits are left out.
CATEGORY_KEYS: dict[str, tuple[str, ...]] = {
    "Downloads": (
        "folder",
        "media_type",
        "preferred_quality",
        "container",
        "audio_format",
        "mp3_quality",
        "download_subs",
        "include_auto_captions",
        "download_thumb",
        "download_scope",
        "audio_language",
        "embed_subs",
        "embed_thumb_in_file",
        "embed_metadata",
        "embed_chapters",
        "split_chapters",
        "sponsorblock",
        "sponsorblock_cats",
        "sub_format",
        "sub_lang",
        "subtitle_delivery_mode",
        "thumbnail_format",
        "write_description",
        "write_infojson",
        "save_comments",
        "filename_format",
        "custom_filename_template",
        "folder_structure",
        "avoid_overwrite",
        "duplicate_action",
        "download_archive_enabled",
        "resume_partial_downloads",
        "max_size_mb",
        "min_free_space_mb",
        "categorize_enabled",
        "force_mkv_merge",
        "advanced_formats",
        "clip_enabled",
        "max_concurrent_downloads",
        "max_concurrent_per_domain",
        "concurrent_fragment_downloads",
        "aria2c_enabled",
        "aria2c_connections",
        "speed_limit",
        "custom_speed",
        "private_mode",
    ),
    "Network": (
        "proxy",
        "proxy_policy",
        "proxy_rules",
        "source_address",
        "force_ip_mode",
        "user_agent",
        "referer",
        "custom_headers",
        "max_retries",
        "retry_delay_seconds",
        "retry_delay_schedule",
        "retry_exponential",
        "retry_network",
        "retry_http",
        "retry_timeout",
        "retry_fragments",
        "retry_extraction",
        "retry_postprocessing",
        "retry_stalled",
        "stall_timeout_seconds",
        "min_request_interval_ms",
        "max_request_interval_ms",
        "per_site_request_delay_ms",
        "per_site_speed_limits",
        "bandwidth_schedules",
        "pause_on_battery",
        "pause_on_metered",
    ),
    "Authentication": ("cookie_source", "cookie_file", "cookie_profile_id"),
    "Appearance": (
        "dark_mode",
        "theme_mode",
        "theme_preset",
        "accent_color",
        "accent_contrast",
        "accent_source",
        "accent_variant",
        "glass_strength",
        "reduce_transparency",
        "ui_density",
        "ui_font_scale",
        "ui_layout_direction",
        "window_material",
        "fx_theme_fade",
        "fx_titlebar",
        "fx_window_fade",
        "ui_level",
    ),
    "Automation": (
        "completion_action",
        "completion_action_delay_seconds",
        "post_download_command",
        "post_download_rules",
        "cloud_upload_enabled",
        "cloud_remote",
        "cloud_upload_mode",
        "watch_folder_enabled",
        "watch_folder_path",
        "clipboard_monitor",
        "scheduled_start",
        "scheduled_start_at",
        "webhook_url",
        "webhook_events",
        "global_hotkey",
        "api_enabled",
        "api_port",
        "lan_enabled",
        "lan_https",
        "auto_verify_enabled",
        "auto_verify_scope",
        "auto_verify_max_size_mb",
    ),
    "Notifications": ("notify_on_complete", "notify_only_when_all_done"),
    "Privacy": ("virus_scan", "virus_scan_delete"),
    "General": (
        "auto_check_ytdlp_updates",
        "auto_check_app_updates",
        "app_update_channel",
        "close_behavior",
        "minimize_to_tray",
        "start_with_windows",
        "start_app_for_browser",
    ),
}


# Keys the "Reset this group" button puts back to the defaults. Only keys whose controls live in the options panel are
# listed: the others (folder, speed limit, concurrency, schedules, appearance, automation) belong to controls that act
# at once somewhere else, and resetting them behind their back would leave the screen out of step.
_WINDOW_OWNED = {
    "folder",
    "categorize_enabled",
    "max_concurrent_downloads",
    "max_concurrent_per_domain",
    "speed_limit",
    "custom_speed",
    "private_mode",
    "per_site_request_delay_ms",
    "per_site_speed_limits",
    "bandwidth_schedules",
    "pause_on_battery",
    "pause_on_metered",
}
RESETTABLE: dict[str, tuple[str, ...]] = {
    cid: tuple(k for k in CATEGORY_KEYS[cid] if k not in _WINDOW_OWNED)
    for cid in ("Downloads", "Network", "Authentication", "Privacy")
}


# Groups whose controls act at once. Their reset goes through the same apply path that import and restore use, so the
# widgets, the theme and the background services follow. Some keys are never reset because they hold something the
# user wrote or a choice with a real side effect: light/dark, commands and rules, the webhook address, folders, the
# network-service address and port, the global hotkey and start-with-Windows.
_KEPT_ON_RESET = {
    "dark_mode",
    "theme_mode",
    "ui_level",
    "completion_action",
    "post_download_command",
    "post_download_rules",
    "cloud_remote",
    "cloud_upload_mode",
    "watch_folder_path",
    "scheduled_start_at",
    "webhook_url",
    "webhook_events",
    "global_hotkey",
    "api_port",
    "lan_enabled",
    "lan_https",
    "start_with_windows",
}
APPLIED_GROUPS = ("Appearance", "Automation", "Notifications", "General")
for _cid in APPLIED_GROUPS:
    RESETTABLE[_cid] = tuple(k for k in CATEGORY_KEYS[_cid] if k not in _KEPT_ON_RESET)


def changed_keys(settings: dict, defaults: dict, keys: tuple[str, ...]) -> list[str]:
    """Keys of `keys` whose saved value differs from the default (a key never saved counts as default)."""
    return [k for k in keys if k in settings and k in defaults and settings[k] != defaults[k]]


class SettingsCategories(QWidget):
    currentChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("settingsTabs")
        self._ids: list[str] = []
        self._labels: list[str] = []
        self._changed: set[str] = set()
        row = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._row = row
        self._narrow = False
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)

        side = QVBoxLayout()
        side.setSpacing(8)
        self.list = QListWidget()
        self.list.setObjectName("settingsCategoryList")
        self.list.setAccessibleName(tr("Settings categories", "SettingsNavigation"))
        self.list.setFixedWidth(190)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.addWidget(self.list, 1)
        row.addLayout(side)

        self.stack = QStackedWidget()
        row.addWidget(self.stack, 1)
        self.list.currentRowChanged.connect(self._row_changed)

    NARROW_BELOW = 760  # px: under this the categories sit in rows above the page instead of beside it

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        narrow = self.width() < self.NARROW_BELOW
        if narrow != self._narrow:
            self._narrow = narrow
            self._row.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
            if narrow:
                self.list.setMinimumWidth(0)
                self.list.setMaximumWidth(16777215)
                self.list.setFlow(QListView.LeftToRight)
                self.list.setWrapping(True)
                self.list.setFixedHeight(84)
            else:
                self.list.setFlow(QListView.TopToBottom)
                self.list.setWrapping(False)
                self.list.setMinimumHeight(0)
                self.list.setMaximumHeight(16777215)
                self.list.setFixedWidth(190)

    # -- the QTabWidget subset the window uses ---------------------------------
    def addTab(self, page: QWidget, label: str, stable_id: str | None = None) -> int:
        self.stack.addWidget(page)
        self._labels.append(label)
        self._ids.append(stable_id or label)
        self.list.addItem(QListWidgetItem())
        index = self.stack.count() - 1
        self._paint(index)
        if index == 0:
            self.list.setCurrentRow(0)
        return index

    def count(self) -> int:
        return self.stack.count()

    def widget(self, index: int) -> QWidget:
        return self.stack.widget(index)

    def currentIndex(self) -> int:
        return self.stack.currentIndex()

    def setCurrentIndex(self, index: int) -> None:
        if 0 <= index < self.count():
            self.list.setCurrentRow(index)

    def tabText(self, index: int) -> str:
        return self._labels[index]

    def setTabText(self, index: int, text: str) -> None:
        self._labels[index] = text
        self._paint(index)

    def tabBar(self) -> SettingsCategories:
        return self

    # -- changed-from-default marks ----------------------------------
    def stable_id(self, index: int) -> str:
        return self._ids[index]

    def set_changed(self, changed: set[str]) -> None:
        self._changed = set(changed)
        for i in range(self.count()):
            self._paint(i)

    def is_changed(self, stable_id: str) -> bool:
        return stable_id in self._changed

    def _paint(self, index: int) -> None:
        item = self.list.item(index)
        dot = "  ●" if self._ids[index] in self._changed else ""
        item.setText(self._labels[index] + dot)
        if dot:
            item.setToolTip(tr("Changed from the defaults", "SettingsNavigation"))
        else:
            item.setToolTip("")

    def _row_changed(self, row: int) -> None:
        if row >= 0:
            self.stack.setCurrentIndex(row)
            self.currentChanged.emit(row)
