"""Qt-free data for the Link info and Format explorer dialogs (same numbers the widget dialogs show)."""
from typing import Any, Dict, List

from core.utils import (build_format_explorer_rows, build_technical_format_rows, format_count, format_duration,
                        format_selector_for_row, format_size, format_upload_date)

TYPE_LABEL = {"video_audio": "Video+Audio", "video": "Video only", "audio": "Audio only"}
AUDIO_CODEC = {"aac": "AAC", "opus": "Opus", "vorbis": "Vorbis", "mp3": "MP3", "flac": "FLAC", "wav": "WAV"}


def _time(seconds) -> str:
    try:
        s = int(float(seconds))
    except (TypeError, ValueError):
        return "—"
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def link_info(url: str, result: Dict[str, Any]) -> Dict[str, Any]:
    info = result.get("info") or {}
    meta: List[str] = []
    dur = info.get("duration_string") or format_duration(info.get("duration"))
    if dur and dur != "Unknown":
        meta.append(dur)
    if info.get("uploader"):
        meta.append(str(info["uploader"]))
    if result.get("website"):
        meta.append(str(result["website"]))
    if info.get("view_count") is not None:
        meta.append(f"{format_count(info['view_count'])} views")
    if result.get("like_count") is not None:
        meta.append(f"{format_count(result['like_count'])} likes")
    if result.get("upload_date"):
        d = format_upload_date(result["upload_date"])
        if d and d != "Unknown":
            meta.append(d)
    if result.get("video_id"):
        meta.append(f"ID {result['video_id']}")
    formats = []
    for r in build_technical_format_rows(result.get("formats") or []):
        formats.append({"id": r["format_id"], "type": TYPE_LABEL[r["type"]], "resolution": r["resolution"],
                        "fps": r["fps_label"], "video": r["vcodec"], "audio": r["acodec"], "bitrate": r["bitrate_label"],
                        "size": r["size"], "container": r["container"] + ("  ·  HDR" if r.get("hdr") else ""),
                        "tip": "  ".join(x for x in (f"vcodec: {r['vcodec_raw']}" if r.get("vcodec_raw") not in (None, "—") else "",
                                                       f"acodec: {r['acodec_raw']}" if r.get("acodec_raw") not in (None, "—") else "") if x)})
    audio = []
    for f in result.get("audio_formats") or []:
        abr, sr = f.get("abr"), f.get("asr") or f.get("sample_rate")
        size = f.get("filesize") or f.get("filesize_approx")
        audio.append({"id": f.get("format_id", ""),
                      "codec": AUDIO_CODEC.get((f.get("acodec") or "").lower().split(".")[0], f.get("acodec") or "—"),
                      "bitrate": f"{abr:.0f} kbps" if abr else "—", "rate": f"{int(sr)} Hz" if sr else "—",
                      "channels": str(f.get("audio_channels") or "—"), "size": format_size(size) if size else "—"})
    chapters = []
    for i, ch in enumerate(info.get("chapters") or [], 1):
        start, end = ch.get("start_time"), ch.get("end_time")
        length = (end - start) if isinstance(start, (int, float)) and isinstance(end, (int, float)) else None
        chapters.append({"n": str(i), "title": ch.get("title") or "", "start": _time(start), "duration": _time(length)})
    return {"title": info.get("title") or url, "meta": "  ·  ".join(meta), "url": url, "formats": formats,
            "audio": audio, "subtitles": [str(x) for x in (result.get("subtitle_langs") or [])], "chapters": chapters,
            "description": str(info.get("description") or "")}


def explorer_rows(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for r in build_format_explorer_rows(result.get("formats") or []):
        out.append({"id": r["format_id"], "type": TYPE_LABEL[r["type"]], "resolution": r["resolution"],
                    "fps": r["fps_label"], "video": r["vcodec"], "audio": r["acodec"], "bitrate": r["bitrate"],
                    "size": r["size"], "channels": str(r["channels"] or "—"),
                    "rate": f"{int(r['sample_rate'])}" if r.get("sample_rate") else "—",
                    "hdr": "HDR" if r["hdr"] else "—", "container": r["container"],
                    "selector": format_selector_for_row(r)})
    return out
