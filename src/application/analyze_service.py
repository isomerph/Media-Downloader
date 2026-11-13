"""Qt-free "analyse a link" step: fetch info, summarise it for a UI, check for duplicates."""
from typing import Any, Callable, Dict, List, Optional

from core import format_choice, playlist_selection
from core.utils import check_link_status, normalize_url


def _duration_text(seconds) -> str:
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def best_thumbnail(info: dict) -> str:
    thumb = info.get("thumbnail")
    if thumb:
        return str(thumb)
    thumbs = [t for t in (info.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
    return str(thumbs[-1]["url"]) if thumbs else ""


def summarize(result: Dict[str, Any], known_ids=(), known_urls=()) -> Dict[str, Any]:
    """Plain, UI-ready description of ``check_link_status`` output."""
    if not result.get("valid"):
        return {"valid": False, "error": result.get("error") or "This link could not be analysed."}
    info = result.get("info") or {}
    formats = result.get("formats") or []
    heights = format_choice.available_heights(formats)
    qualities = [{"value": "Best", "label": "Best",
                  "sizeText": format_choice.size_text(format_choice.estimate_size(formats, None))}]
    for h in heights:
        qualities.append({"value": f"{h}p", "label": f"{h}p",
                          "sizeText": format_choice.size_text(format_choice.estimate_size(formats, h))})
    entries = result.get("entries") or []
    rows: List[Dict[str, Any]] = []
    if result.get("is_playlist"):
        done = set(playlist_selection.downloaded_indexes(entries, known_ids, known_urls))
        for i, e in enumerate(entries):
            failed = playlist_selection.entry_failed(e)
            rows.append({
                "index": i, "title": playlist_selection.entry_title(e, i + 1),
                "duration": playlist_selection.duration_text(playlist_selection.entry_duration(e)),
                "downloaded": i in done, "failed": failed,
                "checked": not failed and i not in done,
            })
    return {
        "valid": True, "error": "",
        "title": info.get("title") or info.get("id") or "",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "thumbnail": best_thumbnail(info),
        "duration": _duration_text(info.get("duration") or result.get("total_duration")),
        "site": result.get("website") or "",
        "videoId": result.get("video_id") or "",
        "urlType": result.get("url_type") or "",
        "isPlaylist": bool(result.get("is_playlist")),
        "playlistCount": result.get("playlist_count") or 0,
        "qualities": qualities,
        "hasVideo": bool(heights),
        "hasAudio": bool(result.get("audio_formats")) or bool(heights),
        "subtitleLangs": result.get("subtitle_langs") or [],
        "entries": rows,
    }


def containers_for(result: Dict[str, Any], quality: str) -> List[Dict[str, Any]]:
    height = format_choice.parse_height(quality)
    return [{"value": c.value, "available": c.available, "note": c.note}
            for c in format_choice.container_choices(result.get("formats") or [], height)]


class AnalyzeService:
    def __init__(self, check: Callable[..., dict] = check_link_status,
                 cookie_opts: Optional[Callable[[], dict]] = None):
        self._check = check
        self._cookie_opts = cookie_opts or (lambda: {})

    def analyze(self, url: str) -> Dict[str, Any]:
        """Blocking network call: run from a worker thread. Returns the raw ``check_link_status`` dict."""
        try:
            return self._check(url, self._cookie_opts())
        except Exception as exc:  # noqa: BLE001
            return {"valid": False, "error": str(exc) or exc.__class__.__name__}


def history_duplicate(entries, url: str, video_id: Optional[str]) -> Optional[dict]:
    normalized = normalize_url(url)
    return next((
        e for e in reversed(list(entries))
        if e.get("status") == "Completed" and (
            (video_id and e.get("video_id") == video_id)
            or (normalized and normalize_url(e.get("url", "")) == normalized))
    ), None)


def duplicate_report(manager, entries, url: str, video_id: Optional[str], title: str,
                     folder, outtmpl: str) -> Dict[str, Any]:
    """Why a download might be a duplicate (history, queue, file on disk, reserved filename)."""
    files = manager.existing_files_for_title(folder, outtmpl, title)
    queued = manager.is_already_queued(url) or manager.queued_item_for_video_id(video_id)
    entry = history_duplicate(entries, url, video_id)
    reserved = manager.title_is_reserved(folder, title)
    reasons: List[str] = []
    if entry:
        when = str(entry.get("date") or "")[:10]
        try:
            from datetime import datetime
            when = datetime.strptime(when, "%Y-%m-%d").strftime("%d %b %Y").lstrip("0")
        except ValueError:
            pass
        reasons.append(f"You already downloaded this on {when}." if when
                       else "This video appears in completed download history.")
    if queued:
        reasons.append("This video is already in the queue.")
    if files:
        reasons.append(f"A file with this name already exists: {files[0].name}")
    elif reserved:
        reasons.append("Another queued download has reserved this filename.")
    return {"duplicate": bool(reasons), "reasons": reasons,
            "canOverwrite": bool((files or entry) and not queued and not reserved)}
