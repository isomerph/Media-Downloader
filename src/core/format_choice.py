"""
Format choices for the Simple download screen (Part 5). Qt-free.

The Simple screen shows two things only: a resolution and a container. Both are
derived from the formats yt-dlp reported, so the user is never offered a choice
that does not exist:

    available_heights(formats)            -> [2160, 1440, 1080, 720, ...]
    height_caption(1080)                  -> 'Full HD'
    container_choices(formats, height)    -> [ContainerChoice('Auto'), ('MP4', ok), ('WebM', ok=False), ...]
    selector_for(height, container)       -> yt-dlp format selector string
    estimate_size(formats, height)        -> bytes or None
    normalize_ui_level(value)             -> 'simple' | 'advanced'
"""

from dataclasses import dataclass
from typing import List, Optional, Sequence

UI_LEVELS = ("simple", "advanced")
DEFAULT_UI_LEVEL = "simple"

CONTAINERS = ("Auto", "MP4", "MKV", "WebM")

# Video codecs each container can hold without re-encoding.
_VIDEO_OK = {
    "MP4": ("avc1", "h264", "hev", "hvc", "av01", "av1"),
    "WebM": ("vp9", "vp09", "vp8", "av01", "av1"),
}
_AUDIO_OK = {
    "MP4": ("mp4a", "aac", "mp3", "ac-3", "ec-3"),
    "WebM": ("opus", "vorbis"),
}

_CAPTIONS = {2160: "4K", 1440: "2K", 1080: "Full HD", 720: "HD", 480: "SD"}


def normalize_ui_level(value) -> str:
    text = str(value or "").strip().lower()
    return text if text in UI_LEVELS else DEFAULT_UI_LEVEL


def _has_video(fmt: dict) -> bool:
    return str(fmt.get("vcodec") or "none") != "none"


def _has_audio(fmt: dict) -> bool:
    return str(fmt.get("acodec") or "none") != "none"


def available_heights(formats: Optional[Sequence[dict]]) -> List[int]:
    """Distinct video heights, tallest first. Audio-only and unknown-height
    formats are ignored."""
    heights = set()
    for fmt in formats or ():
        if not isinstance(fmt, dict) or not _has_video(fmt):
            continue
        try:
            height = int(fmt.get("height") or 0)
        except (TypeError, ValueError):
            continue
        if height > 0:
            heights.add(height)
    return sorted(heights, reverse=True)


def height_label(height: Optional[int]) -> str:
    return "Best" if not height else f"{int(height)}p"


def height_caption(height: Optional[int]) -> str:
    if not height:
        return ""
    return _CAPTIONS.get(int(height), "")


def parse_height(quality_value) -> Optional[int]:
    """'1080p' -> 1080, 'Best' / '' / junk -> None."""
    text = str(quality_value or "").strip()
    if not text or text.lower() == "best":
        return None
    try:
        value = int(text.rstrip("pP"))
    except ValueError:
        return None
    return value if value > 0 else None


@dataclass(frozen=True)
class ContainerChoice:
    value: str
    available: bool
    note: str = ""


def _starts(value, prefixes) -> bool:
    text = str(value or "").lower()
    return any(text.startswith(p) for p in prefixes)


def _fits(formats: Sequence[dict], height: Optional[int], container: str) -> bool:
    """True when a stream set for `container` exists at or below `height`
    (at any height when `height` is None) without re-encoding."""
    if container not in _VIDEO_OK or container not in _AUDIO_OK:
        return False
    video_prefixes, audio_prefixes = _VIDEO_OK[container], _AUDIO_OK[container]

    def tall_enough(fmt):
        try:
            h = int(fmt.get("height") or 0)
        except (TypeError, ValueError):   # extractors sometimes give "N/A"
            h = 0
        return height is None or h <= height

    videos = [f for f in formats if isinstance(f, dict) and _has_video(f) and tall_enough(f)
              and _starts(f.get("vcodec"), video_prefixes)]
    if not videos:
        return False
    if any(_has_audio(f) and _starts(f.get("acodec"), audio_prefixes) for f in videos):
        return True
    return any(
        isinstance(f, dict) and not _has_video(f) and _has_audio(f)
        and _starts(f.get("acodec"), audio_prefixes)
        for f in formats
    )


def container_choices(formats: Optional[Sequence[dict]], height: Optional[int] = None) -> List[ContainerChoice]:
    """Auto and MKV always work (MKV holds anything). MP4 / WebM are offered only
    when matching streams exist, so picking them never forces a re-encode."""
    formats = list(formats or ())
    choices = [ContainerChoice("Auto", True, "Best match for the chosen quality")]
    for name in ("MP4", "MKV", "WebM"):
        if name == "MKV":
            choices.append(ContainerChoice("MKV", True, "Holds any video and audio"))
        elif _fits(formats, height, name):
            choices.append(ContainerChoice(name, True))
        else:
            choices.append(ContainerChoice(name, False, f"No {name}-compatible streams at this quality"))
    return choices


def selector_for(height: Optional[int], container: str = "Auto") -> str:
    """A yt-dlp selector that prefers streams native to `container`, then falls
    back to anything at the same height so the download never fails just because
    the container preference could not be met."""
    cap = f"[height<={int(height)}]" if height else ""
    container = container if container in CONTAINERS else "Auto"
    generic = f"bv*{cap}+ba/b{cap}"
    if container == "MP4":
        return f"bv*{cap}[ext=mp4]+ba[ext=m4a]/{generic}"
    if container == "WebM":
        return f"bv*{cap}[ext=webm]+ba[ext=webm]/{generic}"
    return generic


def estimate_size(formats: Optional[Sequence[dict]], height: Optional[int]) -> Optional[int]:
    """Approximate download size in bytes (None when the site reports no sizes)."""
    from core.utils import estimate_video_size
    value = estimate_video_size(list(formats or ()), height_label(height) if height else "Best")
    return int(value) if value else None


def size_text(num_bytes: Optional[int]) -> str:
    if not num_bytes:
        return ""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return ""
