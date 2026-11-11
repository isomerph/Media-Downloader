"""Live preview of a yt-dlp output template, for the filename option.

Qt-free. The preview is produced by yt-dlp's own template engine on
sample metadata, so it matches what a real download would be called,
including sanitising and date formatting.
"""

import re
from typing import Dict, List, Optional, Tuple

SAMPLE_INFO: Dict[str, object] = {
    "id": "dQw4w9WgXcQ",
    "title": "Sample Video: Part 1",
    "ext": "mp4",
    "uploader": "Sample Channel",
    "channel": "Sample Channel",
    "upload_date": "20260131",
    "playlist": "Sample Playlist",
    "playlist_title": "Sample Playlist",
    "playlist_index": 3,
    "n_entries": 12,
    "height": 1080,
    "width": 1920,
    "resolution": "1920x1080",
    "fps": 30,
    "vcodec": "avc1",
    "acodec": "mp4a",
    "extractor": "youtube",
    "extractor_key": "Youtube",
    "duration": 212,
    "epoch": 1769817600,
}

# (field, short description) offered as one-click insertions.
TOKENS: List[Tuple[str, str]] = [
    ("title", "Title"),
    ("uploader", "Channel / uploader"),
    ("upload_date", "Upload date (YYYYMMDD)"),
    ("id", "Video ID"),
    ("resolution", "Resolution"),
    ("height", "Height (p)"),
    ("playlist_index", "Playlist position"),
    ("playlist_title", "Playlist title"),
    ("extractor", "Site"),
    ("ext", "File extension"),
]


def token_text(field: str) -> str:
    """The template text to insert for ``field``."""
    if field == "playlist_index":
        return "%(playlist_index)03d"
    return f"%({field})s"


def preview_filename(template: str, info: Optional[dict] = None) -> Tuple[Optional[str], List[str]]:
    """Return ``(example file name or None, warnings)``.

    ``None`` means the template is unusable (the warnings say why). Warnings
    are plain English; the UI shows them under the preview.
    """
    template = (template or "").strip()
    if not template:
        return None, ["Enter a template, for example %(title)s.%(ext)s"]
    warnings: List[str] = []
    data = dict(SAMPLE_INFO)
    data.update(info or {})
    try:
        import yt_dlp
        # Never let yt-dlp print its own error: capture and report.
        class _Quiet:
            def debug(self, msg): pass
            def warning(self, msg): pass
            def error(self, msg): warnings.append(str(msg))
        ydl = yt_dlp.YoutubeDL({
            "outtmpl": template, "quiet": True, "no_warnings": True,
            "logger": _Quiet(),
        })
        name = ydl.prepare_filename(data)
    except Exception as error:  # noqa: BLE001
        text = str(error).replace("ERROR: ", "")
        return None, [f"This template isn't valid: {text}"]
    if not name:
        return None, ["This template produces an empty name."]
    if "%(ext)s" not in template and not re.search(r"\.\w{2,4}$", name):
        warnings.append(
            "No %(ext)s in the template, so files will be saved without an extension."
        )
    known = {k for k in data}
    for field in re.findall(r"%\(([A-Za-z_][\w]*)", template):
        if field not in known:
            warnings.append(
                f"%({field})s isn't a field this preview knows; it may be empty (NA) "
                "for some videos."
            )
    if "/" in name or "\\" in name:
        warnings.append("The / in the template creates subfolders.")
    return name, warnings
