"""DownloadJob: the thing the UI actually edits, instead of threading a (split out of queue_manager.py)."""

from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
from core.base import (
    DEFAULT_QUEUE,
)





# ============================================================================
# download_job - DownloadJob: the thing the UI actually edits, instead of threading a
# ============================================================================

@dataclass
class DownloadJob:
    url: str
    options: dict
    title: str
    folder: str
    website: str = "Unknown"
    reserved_folder: Optional[str] = None
    reserved_title: Optional[str] = None
    private: bool = False
    group_id: Optional[str] = None
    group_title: Optional[str] = None
    video_id: Optional[str] = None
    download_settings: Optional[dict] = None
    retry_policy: Optional[dict] = None
    estimated_size_bytes: Optional[int] = None
    queue: str = DEFAULT_QUEUE

    def enqueue_with(self, queue_manager, auto_start: bool = True):
        """Hands this job to QueueManager.enqueue() using its existing
        keyword-argument signature - the one place a DownloadJob's
        fields get unpacked back into that call.

        L21: `auto_start` is forwarded so bulk enqueue paths can suppress
        the per-item scheduler kick and call _try_start_next() once at
        the end. Without this, a 300-video playlist ran _try_start_next
        (O(n) each) 300 times, which is O(n²) and made the UI stall for
        several seconds on large playlists."""
        kwargs = dict(
            website=self.website,
            reserved_folder=self.reserved_folder,
            reserved_title=self.reserved_title,
            private=self.private,
            video_id=self.video_id,
            download_settings=self.download_settings,
            retry_policy=self.retry_policy,
            estimated_size_bytes=self.estimated_size_bytes,
            queue=self.queue,
            auto_start=auto_start,
        )
        if self.group_id:
            kwargs["group_id"] = self.group_id
        if self.group_title:
            kwargs["group_title"] = self.group_title
        return queue_manager.enqueue(self.url, self.options, self.title, self.folder, **kwargs)
