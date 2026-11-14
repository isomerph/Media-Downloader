"""Build real download options (the same ones the widget UI uses) without any visible widget.

``PanelOptions`` owns a hidden ``OptionsPanel`` loaded from the saved settings and runs the shared option
builders in ``core.download_service``. That keeps behaviour identical to the classic window (network,
cookies, archive, subtitles, thumbnails, SponsorBlock, clip, sidecar files, raw options...). Replace the
hidden panel with a pure settings object later without changing callers.
"""
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from core import download_service as ds

#: preset -> (media type, quality, format-selector override)
PRESETS = {
    "video": ("video", None, None),
    "best_video": ("video", "Best", None),
    "quick720": ("video", "720p", None),
    "video_only": ("video", "Best", "bestvideo/best"),
    "audio": ("audio", None, None),
    "music": ("audio", None, None),
}


def site_name(url: str) -> str:
    host = (urlparse(url).hostname or "Unknown").removeprefix("www.")
    parts = host.split(".")
    core = parts[-2] if len(parts) >= 2 else parts[0]
    return core.capitalize() or "Unknown"


class PanelOptions:
    """Options source for QueueService. ``settings`` is the dict from ``core.persistence.load_settings``."""

    def __init__(self, settings: Optional[Dict[str, Any]] = None, panel=None):
        self.settings = dict(settings or {})
        if panel is None:
            from ui.options_panel import OptionsPanel      # imported lazily: needs a QApplication
            panel = OptionsPanel()
            panel.apply_settings(self.settings)
        self.panel = panel

    @property
    def base_folder(self) -> Path:
        return Path(self.settings.get("folder") or (Path.home() / "Downloads"))

    def reload(self, settings: Dict[str, Any]) -> None:
        self.settings = dict(settings)
        self.panel.apply_settings(self.settings)

    @contextmanager
    def overriding(self, overrides: Optional[Dict[str, Any]]):
        """Apply per-download overrides to the panel and settings for the duration of one enqueue, then
        restore the saved ones. Nothing here is written to the saved settings."""
        if not overrides:
            yield
            return
        saved = self.settings
        merged = dict(saved)
        merged.update(overrides)
        self.settings = merged
        self.panel.apply_settings(merged)
        try:
            yield
        finally:
            self.settings = saved
            self.panel.apply_settings(saved)

    def retry_policy(self) -> dict:
        return self.panel.retry_policy()

    # ---- helpers used by the analyse -> enqueue flow ------------------------------------------------
    def outtmpl(self) -> str:
        return self.panel.current_outtmpl()

    def avoid_overwrite(self) -> bool:
        return bool(self.panel.avoid_overwrite())

    def folder_for(self, url: str, media: str = "video", website: Optional[str] = None,
                   playlist_title: Optional[str] = None) -> Path:
        from core.utils import resolve_playlist_folder
        p = self.panel
        website = website or site_name(url)
        if playlist_title is not None:
            folder = resolve_playlist_folder(
                self.base_folder, playlist_title, website,
                subdirectory_extractor=p.subdirectory_extractor(),
                subdirectory_playlist_title=bool(self.settings.get("subdirectory_playlist_title", True)))
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError:
                return self.base_folder
            return folder
        return ds.resolve_standalone_folder(
            self.base_folder, website, folder_structure=p.folder_structure(), media_type=media,
            subdirectory_extractor=p.subdirectory_extractor(),
            video_folder_name=self.settings.get("video_folder_name", "Videos"),
            audio_folder_name=self.settings.get("audio_folder_name", "Audio"))

    def build(self, url: str, preset: str = "video", *, media: Optional[str] = None,
              quality: Optional[str] = None, container: Optional[str] = None,
              folder: Optional[Path] = None, outtmpl: Optional[str] = None,
              website: Optional[str] = None, selector: Optional[str] = None,
              audio_formats: Optional[list] = None, audio_format_id: Optional[str] = None,
              noplaylist: bool = True) -> Dict[str, Any]:
        """Pieces ``QueueManager.enqueue`` needs. Overrides come from the analyse step; with none given
        this is a one-click download of a link that has not been analysed."""
        p_media, p_quality, p_selector = PRESETS.get(preset, PRESETS["video"])
        media = media or p_media
        selector = selector if selector is not None else p_selector
        p = self.panel
        (p.video_radio if media == "video" else p.audio_radio).setChecked(True)
        p.container_combo.setCurrentText(container or self.settings.get("container") or "Auto")
        website = website or site_name(url)
        folder = Path(folder) if folder else self.folder_for(url, media, website)
        retry = p.retry_policy()
        options, warning = ds.build_base_options(
            p, retry, folder, outtmpl or p.current_outtmpl(),
            aux_paths=ds.aux_subfolder_paths(folder, enabled_checks={}, settings=self.settings),
        )
        options["noplaylist"] = noplaylist
        quality = quality or p_quality or p.preferred_quality() or "Best"
        options.update(ds.build_media_options(
            p, quality, audio_formats, audio_format_id, None, format_selector_override=selector))
        snapshot = ds.download_settings_snapshot(
            panel=p.current_settings_dict(), quick_preset=preset, folder=folder, quality=quality,
            selector=selector, vbr=None, fps=None, vcodec=None, acodec=None,
        )
        return {"options": options, "folder": str(folder), "website": website, "retry_policy": retry,
                "download_settings": snapshot, "warning": warning}
