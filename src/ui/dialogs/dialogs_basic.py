"""Secondary dialogs: dependency checker, download statistics, about box,.

Split into modules; this file re-exports everything."""

# ruff: noqa: F401
from ui.dialogs.dialogs_common import (
    _REPAIR_HINTS,
    _guarded,
    _muted,
    _number_sort_key,
    summarize_dependency_results,
)
from ui.dialogs.dialogs_cookies import (
    CookieProfileEditDialog,
    CookieProfilesDialog,
    DownloadProfilesDialog,
)
from ui.dialogs.dialogs_deps_sites import (
    DependencyDialog,
    SupportedSitesDialog,
    show_about_dialog,
    show_shortcuts_dialog,
)
from ui.dialogs.dialogs_playlist import (
    FormatExplorerDialog,
    PlaylistDownloadDialog,
    SearchSitesDialog,
    _playlist_duration_text,
    _playlist_entry_date,
    _playlist_entry_duration,
    _playlist_entry_failed,
    _playlist_entry_key,
    _SortableTableItem,
)
from ui.dialogs.dialogs_schedule import (
    BandwidthScheduleDialog,
    SiteProfilesDialog,
    SubtitleLanguagesDialog,
)
from ui.dialogs.dialogs_storage import (
    StorageCleanupDialog,
)
from ui.dialogs.dialogs_urls import (
    IgnoredLinksDialog,
    URLPreviewDialog,
    URLRulesDialog,
    _preview_url_batch,
)
