"""The shape of one queue entry (``QueueManager.queue_items[item_id]``).

It stays a plain ``dict`` at run time (it is saved to JSON and passed to the UI as is); the ``TypedDict`` only lets
mypy catch a misspelt key. Every key is optional because entries are built in stages: ``enqueue`` sets the first
group, the worker adds progress and result keys later, and entries restored from an older queue file may lack some."""

from __future__ import annotations

from typing import Any, TypedDict


class QueueItem(TypedDict, total=False):
    # -- set by enqueue
    url: str
    options: dict[str, Any]
    title: str
    status: str
    error: str | None
    folder: str | None
    priority: str
    queue: str
    retry_count: int
    group_id: str | None
    group_title: str
    website: str
    domain: str
    reserved_folder: str | None
    reserved_title: str | None
    video_id: str | None
    download_settings: dict[str, Any]
    retry_policy: dict[str, Any]
    estimated_size_bytes: int | None
    private: bool
    # -- progress and result, written while the download runs
    percentage: float
    speed: float | None
    eta: float | None
    average_speed: float | None
    peak_speed: float | None
    downloaded_time: float
    connection_count: int | None
    format_info: str
    actual_format_id: str
    format_warning: str
    file_path: str | None
    file_size_bytes: int
    total_bytes: int
    downloaded_bytes: int
    final_total_bytes: int
    final_downloaded_bytes: int
    fragment_count: int
    fragment_index: int
    speed_history: list[Any]
    waiting_for: str
    error_category: str
    error_title: str
    # -- verification and scanning
    verification_status: str
    verification_error: str
    verification_checked_at: float
    verification_history: list[Any]
    saved_files: list[str]  # F34: the subtitle or picture files a subtitles-only / thumbnail-only job wrote
    cloud_state: str  # '', 'uploading', 'uploaded' or 'failed' (the optional rclone upload)
    scan_status: str
    scan_detail: str
    # -- internal bookkeeping (leading underscore: never saved)
    _last_downloaded_bytes: float
    _last_fragment_index: int
    _last_progress_at: float | None
    _pending_removal: bool
    _pool_proxy: str
    _route: dict[str, Any]
    _route_base: str
    _route_pool: tuple[str, ...]
    _route_replan: bool
    _direct_failures: int
    _proxy_failures: int
    proxy_policy: str  # F33: per-download override of the proxy policy ('' = use the rules and the default)
    _restart_requested: bool
    _scan_done: bool
    _speed_last: float
    _stall_kill_pending: bool
    _status_text_override: tuple[str, Any]
    _verification_action: str
    _verification_finished: bool
