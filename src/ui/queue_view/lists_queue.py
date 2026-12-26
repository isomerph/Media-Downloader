"""Queue tab: download cards (default) plus a compact table view, driven.

Split into modules; this file re-exports everything."""

from ui.queue_view.lists_queue_cards import (
    _AUDIO_EXTS,
    _VIDEO_EXTS,
    QueueGroupHeader,
    QueueItemCard,
    _confirm_plain,
    _group_status_display,
    _muted,
    _priority_display,
    _safe_pct,
    _status_display,
    library_dialogs,
)
from ui.queue_view.lists_queue_widget import (
    QueueWidget,
)

# Re-exports kept for existing callers and for tests that patch these names (see E6 in the roadmap).
__all__ = [
    "QueueGroupHeader",
    "QueueItemCard",
    "QueueWidget",
    "_AUDIO_EXTS",
    "_VIDEO_EXTS",
    "_confirm_plain",
    "_group_status_display",
    "_muted",
    "_priority_display",
    "_safe_pct",
    "_status_display",
    "library_dialogs",
]
