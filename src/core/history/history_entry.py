"""The shape of one history entry (what ``history_entry`` emits and the History page saves and shows).

Like ``QueueItem`` it stays a plain ``dict`` at run time (it is saved to JSON); the ``TypedDict`` documents the keys and
lets type checking catch a misspelt one. Every key is optional: entries are built by several paths (a finished
download, a torrent, an import) and old history files lack newer keys."""

from __future__ import annotations

from typing import Any, TypedDict


class HistoryEntry(TypedDict, total=False):
    # -- what was downloaded
    id: str
    title: str
    url: str
    website: str
    video_id: str | None
    kind: str
    imported: bool
    # -- the result
    status: str
    success: bool
    error: str | None
    error_category: str
    suggestion: str
    folder: str
    file_path: str | None
    size: str
    size_bytes: int
    format: str
    duration: float
    date: str
    time: str
    # -- checks done after the download
    file_sha256: str | None
    verification_status: str
    verification_error: str | None
    verification_checked_at: str
    verification_history: list[dict[str, Any]]
    scan_status: str | None
    scan_detail: str
    format_warning: str | None
    # -- what the user did with it
    favorite: bool
    watched: bool
    watch_later: bool
    tags: list[str]
    # -- to repeat the download
    download_settings: dict[str, Any]
    download_options: dict[str, Any]
