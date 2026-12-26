"""Format labels, quality selectors, size estimates and the link status check (split out of core.utils)."""

import math
import re
from collections import OrderedDict
from urllib.parse import parse_qs, urlparse

import yt_dlp

import core.utils as _utils  # read at call time: core.utils imports this module
from core.base import (
    ACODEC_SELECTOR_PREFIX,
    AUDIO_FORMAT_CODEC,
    AUDIO_FORMAT_FAMILY,
    AUDIO_FORMATS_WITH_BITRATE,
    VCODEC_SELECTOR_PREFIX,
    VIDEO_QUALITY_PRESETS,
)
from core.formatting import format_size
from core.net.ydl_guard import guard_ydl
from core.system import suppressed


def source_audio_family(fmt: dict | None) -> str | None:
    """Codec family ('aac', 'opus', 'vorbis', 'flac', 'mp3', 'wav') of a
    yt-dlp audio format dict, or None if it can't be told. Prefers the
    reported acodec; falls back to the container extension, except for
    .webm, which could hold Opus or Vorbis and so stays unknown."""
    if not fmt:
        return None
    acodec = (fmt.get("acodec") or "").lower()
    ext = (fmt.get("ext") or "").lower()
    if acodec.startswith("mp4a") or acodec == "aac":
        return "aac"
    if acodec.startswith("opus"):
        return "opus"
    if acodec.startswith("vorbis"):
        return "vorbis"
    if acodec == "flac":
        return "flac"
    if acodec.startswith("mp3"):
        return "mp3"
    if acodec.startswith("pcm") or ext == "wav":
        return "wav"
    return {
        "m4a": "aac",
        "aac": "aac",
        "opus": "opus",
        "ogg": "vorbis",
        "flac": "flac",
        "mp3": "mp3",
        "wav": "wav",
    }.get(ext)


def build_audio_postprocessor(output_format: str, bitrate_label: str, source_fmt: dict | None = None) -> dict | None:
    """The FFmpegExtractAudio postprocessor for an audio-only download,
    or None when nothing should be converted ("Auto" keeps the source
    audio exactly as downloaded).

    A bitrate is only passed for lossy targets, only when one was
    actually chosen (not "Auto"), and only when the source is a
    *different* codec family - if the source is already in the target
    family (say Opus source -> Opus target) yt-dlp can copy the stream,
    and forcing a bitrate would just re-encode lossy audio for a worse
    result at no benefit."""
    codec = AUDIO_FORMAT_CODEC.get(output_format)
    if codec is None:
        return None
    pp = {"key": "FFmpegExtractAudio", "preferredcodec": codec}
    if output_format in AUDIO_FORMATS_WITH_BITRATE:
        digits = re.match(r"\s*(\d+)", bitrate_label or "")
        same_family = source_audio_family(source_fmt) == AUDIO_FORMAT_FAMILY[output_format]
        if digits and not same_family:
            pp["preferredquality"] = digits.group(1)
    return pp


_CLIP_PLAIN_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")


def parse_clip_time(text: str) -> float | None:
    """Parse 'hh:mm:ss', 'mm:ss', or plain seconds into seconds.

    Returns None for empty or invalid input.

    M14: the previous implementation accepted several malformed inputs
    it should have rejected:
      * "1e3" was accepted as 1000.0 - Python's float() reads
        scientific notation, which is not a time format.
      * "1:60:00" was accepted as 7200.0 - the minute field was only
        checked for non-negativity, not for the 0-59 range.
      * Any number of colon-separated parts was accepted, so
        "1:2:3:4:5" produced a nonsense result.

    The parser is now strict:
      * no colon: non-negative plain seconds
      * one colon: mm:ss (seconds < 60)
      * two colons: hh:mm:ss (minutes < 60, seconds < 60)
      * anything else: None
    """
    text = (text or "").strip()
    if not text:
        return None

    if ":" not in text:
        if not _CLIP_PLAIN_NUMBER_RE.match(text):
            return None
        try:
            value = float(text)
        except ValueError:
            return None
        return value if 0 <= value < float("inf") else None

    parts = text.split(":")
    if len(parts) not in (2, 3):
        return None

    stripped_parts = [p.strip() for p in parts]
    if any(not _CLIP_PLAIN_NUMBER_RE.match(p) for p in stripped_parts):
        return None
    try:
        numbers = [float(p) for p in stripped_parts]
    except ValueError:
        return None

    if not all(math.isfinite(n) for n in numbers):
        return None
    if len(parts) == 3:
        hours, minutes, seconds = numbers
        if minutes >= 60 or seconds >= 60:
            return None
        return hours * 3600 + minutes * 60 + seconds

    # mm:ss - allow minutes > 59 as a practical convenience, but
    # seconds must be < 60.
    minutes, seconds = numbers
    if seconds >= 60:
        return None
    return minutes * 60 + seconds


def validate_clip(start_text: str, end_text: str) -> tuple[bool, str]:
    """Validate a clip range entered in the options panel.

    Returns (ok, error_message). Checks:
      * each non-blank side parses cleanly via parse_clip_time
      * the resulting range is non-empty (end > start)
      * the start side, if blank, defaults to 0.0 (start of video)
      * the end side, if blank, means "to end of video"

    Used by main.py before enqueue (to refuse the batch with a clear
    dialog instead of silently downloading the whole video) and by
    persistence.validate_settings (to fall back to defaults rather
    than store a value the parser will reject on next load)."""
    start_text = (start_text or "").strip()
    end_text = (end_text or "").strip()

    start = 0.0
    if start_text:
        parsed_start = parse_clip_time(start_text)
        if parsed_start is None:
            return False, f"Invalid start time: {start_text!r}"
        start = parsed_start

    if end_text:
        end = parse_clip_time(end_text)
        if end is None:
            return False, f"Invalid end time: {end_text!r}"
        if end <= start:
            return False, f"End time ({end}s) must be after start time ({start}s)"

    return True, ""


def check_link_status(url, cookie_opts=None):
    try:
        selected_video_ids = parse_qs(urlparse(url).query).get("v", [])
        selected_video_id = selected_video_ids[0] if selected_video_ids else None
        base_opts = {
            "quiet": True,
            "no_warnings": True,
            "logger": _utils.QuietLogger(),
            **_utils.resolve_optional_ydl_extras(),
            **(cookie_opts or {}),
        }
        with yt_dlp.YoutubeDL({**base_opts, "extract_flat": True}) as ydl:
            guard_ydl(ydl, url)
            flat_info = ydl.extract_info(url, download=False)
            if (
                isinstance(flat_info, dict)
                and flat_info.get("_type") == "url"
                and flat_info.get("url")
                and flat_info["url"] != url
            ):
                flat_info = ydl.extract_info(flat_info["url"], download=False) or flat_info

        if not isinstance(flat_info, dict):
            return {"valid": False, "error": "No information could be extracted for this link."}
        is_playlist = flat_info.get("_type") == "playlist" or "entries" in flat_info
        selected_video_entry = None

        if is_playlist:
            # Unavailable videos can show up as None entries; they are not downloadable and must not crash the check.
            flat_entries = [entry for entry in (flat_info.get("entries") or []) if isinstance(entry, dict)]
            if selected_video_id:
                selected_video_entry = next(
                    (entry for entry in flat_entries if str(entry.get("id")) == selected_video_id),
                    None,
                )
            playlist_count = len(flat_entries)
            playlist_id = flat_info.get("id")
            durations = [
                e.get("duration")
                for e in flat_entries
                if isinstance(e.get("duration"), (int, float))
                and not isinstance(e.get("duration"), bool)
                and math.isfinite(e.get("duration"))
                and e.get("duration") > 0
            ]
            total_duration = sum(durations) if durations and len(durations) == len(flat_entries) else None
            first_titles = [e.get("title") or "Untitled" for e in flat_entries[:5]]

            sample = {}
            sample_entry = selected_video_entry or (flat_entries[0] if flat_entries else None)
            if sample_entry:
                first_url = _utils.resolve_entry_url(sample_entry)
                if first_url:
                    try:
                        with yt_dlp.YoutubeDL(base_opts) as ydl2:
                            guard_ydl(ydl2, url)
                            sample = ydl2.extract_info(first_url, download=False) or {}
                    except Exception:
                        sample = {}
            display_info = flat_info
            formats = sample.get("formats", [])
            entries = flat_entries
        else:
            playlist_count = None
            playlist_id = None
            total_duration = None
            first_titles = []
            sample = flat_info
            display_info = flat_info
            formats = flat_info.get("formats", [])
            entries = None
            try:
                from core.net import info_cache

                info_cache.put(url, flat_info, base_opts)
            except Exception:  # noqa: BLE001 - the cache only saves time
                suppressed.note()

        website = display_info.get("extractor_key") or display_info.get("extractor")
        if not website:
            website = urlparse(url).netloc or "Unknown"

        resolutions = set()
        audio_formats = []
        for fmt in formats:
            height = fmt.get("height")
            if height is not None and fmt.get("vcodec") != "none":
                resolutions.add(height)
            if fmt.get("vcodec") == "none" and fmt.get("acodec") != "none":
                audio_formats.append(fmt)
        audio_formats = dedupe_audio_formats(audio_formats)

        # .get(key, {}) only supplies {} when the key is *missing*; several
        # extractors explicitly set the key to None (e.g. yt-dlp's generic
        # extractor, and some site-specific ones when a video has neither
        # manual nor auto captions). `None.keys()` raised AttributeError and
        # the whole link was reported invalid — exactly the M21 symptom.
        # `(x or {})` collapses both "missing" and "explicitly None" to an
        # empty dict.
        manual_subs = set((sample.get("subtitles") or {}).keys())
        auto_subs = set((sample.get("automatic_captions") or {}).keys())
        subtitle_langs = sorted(manual_subs | auto_subs)

        return {
            "valid": True,
            "is_playlist": is_playlist,
            "url_type": _utils.detect_url_type(url, sample or flat_info),
            "playlist_count": playlist_count,
            "playlist_id": playlist_id,
            "selected_video_id": selected_video_id,
            "selected_video_entry": selected_video_entry,
            "total_duration": total_duration,
            "first_titles": first_titles,
            "entries": entries,
            "website": website,
            "video_id": sample.get("id"),
            "like_count": sample.get("like_count"),
            "upload_date": sample.get("upload_date"),
            "resolutions": sorted(resolutions, reverse=True),
            "formats": formats,
            "audio_formats": audio_formats,
            "subtitle_langs": subtitle_langs,
            "info": display_info,
        }

    except yt_dlp.utils.DownloadError as e:
        return {"valid": False, "error": _utils.clean_error_text(str(e))}
    except Exception as e:
        return {"valid": False, "error": f"Unexpected error: {_utils.clean_error_text(str(e))}"}


_LOSSLESS_EXTS = frozenset({"flac", "wav", "alac", "aiff", "aif"})


def audio_label(fmt: dict) -> str:
    bitrate = fmt.get("abr")
    ext = str(fmt.get("ext", "unknown"))
    if not bitrate and ext.lower() in _LOSSLESS_EXTS:
        return f"Lossless ({ext})"  # D09: a bitrate is meaningless for FLAC/WAV/ALAC; "Unknown bitrate" misleads
    bitrate_text = f"{bitrate:.0f} kbps" if bitrate else "Unknown bitrate"
    return f"{bitrate_text} ({ext})"


_VCODEC_LABELS = (
    (("avc1", "h264"), "H.264"),
    (("vp9", "vp09"), "VP9"),
    (("vp8", "vp08"), "VP8"),
    (("av01", "av1"), "AV1"),
    (("hev1", "hvc1", "h265", "hevc"), "HEVC"),
)


def simplify_vcodec(vcodec: str) -> str | None:
    if not vcodec or vcodec == "none":
        return None
    v = vcodec.lower()
    for prefixes, label in _VCODEC_LABELS:
        if v.startswith(prefixes):
            return label
    return vcodec.split(".")[0].upper()


def format_bitrate(kbps) -> str | None:
    if not kbps:
        return None
    kbps = float(kbps)
    if kbps >= 1000:
        return f"{kbps / 1000:.1f} Mbps"
    return f"{kbps:.0f} kbps"


def is_hdr_format(fmt: dict) -> bool:
    dynamic_range = (fmt.get("dynamic_range") or "").upper()
    if dynamic_range and dynamic_range != "SDR":
        return True
    return "HDR" in (fmt.get("format_note") or "").upper()


_HDR_NAMES = {"HDR10": "HDR10", "HDR10+": "HDR10+", "HLG": "HLG", "DV": "Dolby Vision"}


def hdr_label(fmt: dict) -> str:
    """ "HDR10", "HDR10+", "HLG", "Dolby Vision", plain "HDR" when the site only says HDR, or "" for SDR.
    This is what the site reports about the stream; it is not a promise about the saved file."""
    if not is_hdr_format(fmt):
        return ""
    reported = (fmt.get("dynamic_range") or "").upper()
    return _HDR_NAMES.get(reported, "HDR")


def build_video_format_label(fmt: dict) -> str:
    parts = []
    height = fmt.get("height")
    parts.append(f"{height}p" if height else (fmt.get("format_note") or "Unknown"))

    fps = fmt.get("fps")
    if fps:
        parts.append(f"{int(fps)} FPS")

    codec = simplify_vcodec(fmt.get("vcodec") or "")
    if codec:
        parts.append(f"{codec} {hdr_label(fmt)}" if is_hdr_format(fmt) else codec)

    bitrate = format_bitrate(fmt.get("tbr") or fmt.get("vbr"))
    if bitrate:
        parts.append(bitrate)

    return " \u2022 ".join(parts)


def build_video_format_map(formats: list) -> "OrderedDict":
    video_formats = [f for f in formats if f.get("vcodec") and f.get("vcodec") != "none" and f.get("height")]
    video_formats.sort(
        key=lambda f: (f.get("height") or 0, f.get("tbr") or f.get("vbr") or 0, f.get("fps") or 0),
        reverse=True,
    )

    base_labels = [build_video_format_label(f) for f in video_formats]
    counts: dict[str, int] = {}
    for label in base_labels:
        counts[label] = counts.get(label, 0) + 1

    mapping = OrderedDict()
    for fmt, label in zip(video_formats, base_labels, strict=False):
        fmt_id = fmt.get("format_id", "")
        display = f"{label} [{fmt_id}]" if counts[label] > 1 else label
        mapping[display] = {
            "format_id": fmt_id,
            "needs_audio": fmt.get("acodec") in (None, "none"),
            "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
            "height": fmt.get("height"),
        }
    return mapping


def build_audio_format_map(audio_formats: list) -> "OrderedDict":
    base_labels = [audio_label(fmt) for fmt in audio_formats]
    counts: dict[str, int] = {}
    for label in base_labels:
        counts[label] = counts.get(label, 0) + 1

    mapping = OrderedDict()
    for fmt, label in zip(audio_formats, base_labels, strict=False):
        fmt_id = fmt.get("format_id", "")
        display = f"{label} [{fmt_id}]" if counts[label] > 1 else label
        mapping[display] = fmt_id
    return mapping


def dedupe_audio_formats(audio_formats: list) -> list:
    """YouTube (and some other sites) list the same audio track multiple
    times across HLS/DASH/progressive manifests, often with abr missing
    on the HLS copies. Keep one representative format per (ext, rounded
    bitrate) group - preferring the copy that actually has a known
    bitrate and/or filesize - so the quality dropdown and info panel
    don't show 20+ near-identical "Unknown bitrate" entries."""
    best_by_key: OrderedDict[tuple, dict] = OrderedDict()
    for fmt in audio_formats:
        abr = fmt.get("abr")
        ext = fmt.get("ext", "unknown")
        key = (ext, round(abr / 5) * 5 if abr else None)
        existing = best_by_key.get(key)
        if existing is None:
            best_by_key[key] = fmt
            continue
        existing_score = (
            existing.get("abr") is not None,
            bool(existing.get("filesize") or existing.get("filesize_approx")),
        )
        candidate_score = (fmt.get("abr") is not None, bool(fmt.get("filesize") or fmt.get("filesize_approx")))
        if candidate_score > existing_score:
            best_by_key[key] = fmt

    deduped = list(best_by_key.values())
    known_exts = {f.get("ext") for f in deduped if f.get("abr") is not None}
    deduped = [f for f in deduped if f.get("abr") is not None or f.get("ext") not in known_exts]
    deduped.sort(key=lambda f: f.get("abr") or 0, reverse=True)
    return deduped


_LANGUAGE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")


def clean_audio_languages(value) -> list[str]:
    """ "en, de" (or a list) -> ['en', 'de']: language codes only, no repeats, at most 8. Anything that is not
    a plain code is dropped, so a typed value can never add a clause to the selector."""
    items = value.replace(";", ",").split(",") if isinstance(value, str) else list(value or ())
    seen: list[str] = []
    for raw in items:
        code = str(raw).strip()
        if _LANGUAGE_RE.match(code) and code.lower() not in (s.lower() for s in seen):
            seen.append(code)
    return seen[:8]


def video_format_selector(
    quality_value: str,
    fps: int | None = None,
    vcodec_label: str | None = None,
    acodec_label: str | None = None,
    max_vbr: int | None = None,
    max_size_bytes: int | None = None,
    audio_languages: list[str] | None = None,
) -> str:
    """Builds a yt-dlp format-selector string for Simple-mode video
    downloads. fps/vcodec_label/acodec_label are the friendly filter
    dropdowns next to the Resolution combo (video_tab.py) - each is
    "Any"/None unless the person actually narrowed it down, and each
    just appends one more yt-dlp filter clause rather than requiring an
    exact enumerated format_id the way Advanced mode or the Format
    Explorer do. That makes this robust across sites/formats it's never
    seen (unlike picking a specific format_id, a filter clause that
    matches nothing just falls through to yt-dlp's own "best" fallback),
    at the cost of not guaranteeing an exact match exists.

    Note the "<=?" (rather than "<=") on the fps and vbr clauses.
    yt-dlp treats a bare comparison against a field the format doesn't
    report as a *failure* of that filter, so on sites whose video
    streams don't publish fps and/or vbr, filtering on either silently
    excluded every matching format and ended in "Requested format is
    not available" - despite there being perfectly good streams below
    the cap. The trailing "?" flips that so a missing field passes the
    filter: it means "≤ N, or unknown", which is what a user typing a
    cap actually intends (they want to avoid *known*-too-fast/too-big
    formats, not to require the metadata to exist).

    The height clause is deliberately left as a bare "<=" because real
    video formats always report a height, and both sides of the "/"
    already scope it to a stream type (video / combined) where that
    field is guaranteed present. Same for the "vcodec^=" / "acodec^="
    prefixes, which the surrounding bestvideo / bestaudio selectors
    guarantee are always present.
    max_size_bytes, when set, adds a filesize_approx<=?N clause to both
    the video side and the combined fallback. Same reasoning as fps/vbr:
    a stream whose size is unknown passes the filter, because refusing
    to download anything is worse than a download that might exceed the
    cap. When that "unknown size" case fires, the caller should warn the
    user - see utils.pick_format_under_size.
    """
    height = None
    if quality_value and quality_value != "Best":
        try:
            height = int(str(quality_value).rstrip("p"))
        except ValueError:
            height = None

    video_clauses = []
    audio_clauses = []
    if height is not None:
        video_clauses.append(f"height<={height}")
        audio_clauses.append(f"height<={height}")
    if fps:
        # <=? : "at most N, or unknown" - see docstring.
        video_clauses.append(f"fps<=?{int(fps)}")
    if max_vbr:
        # <=? : "at most N, or unknown" - see docstring.
        video_clauses.append(f"vbr<=?{int(max_vbr)}")
        audio_clauses.append(f"vbr<=?{int(max_vbr)}")
    if max_size_bytes:
        # Same "at most N, or unknown" rule as fps/vbr. A known size
        # over the cap is excluded; an unknown size passes through
        # because refusing to download anything is worse than
        # downloading a stream that might exceed the cap. The caller
        # (pick_format_under_size / main._on_tab_check_complete)
        # warns the user when the cap couldn't be enforced.
        size_clause = f"filesize_approx<=?{int(max_size_bytes)}"
        video_clauses.append(size_clause)
        audio_clauses.append(size_clause)
    vcodec_prefix = VCODEC_SELECTOR_PREFIX.get(vcodec_label or "")
    if vcodec_prefix:
        video_clauses.append(f"vcodec^={vcodec_prefix}")
    # acodec_prefix is only applied to the "bestaudio" side of the split
    # below, not the combined-format fallback - a combined format's
    # audio codec isn't filterable the same way without risking zero
    # matches for a video whose "best" fallback never gets used anyway.
    acodec_prefix = ACODEC_SELECTOR_PREFIX.get(acodec_label or "")
    video_part = "bestvideo" + ("[" + "][".join(video_clauses) + "]" if video_clauses else "")
    audio_part = "bestaudio" + (f"[acodec^={acodec_prefix}]" if acodec_prefix else "")
    fallback_part = "best" + ("[" + "][".join(audio_clauses) + "]" if audio_clauses else "")
    languages = clean_audio_languages(audio_languages)
    if languages:
        # F35: the wanted language(s) first; a video that does not list them (or does not tag its audio at all)
        # falls through to the plain choice below, so the download never fails for a missing language.
        wanted = "+".join(
            "bestaudio" + (f"[acodec^={acodec_prefix}]" if acodec_prefix else "") + f"[language^={lang}]"
            for lang in languages
        )
        return f"{video_part}+{wanted}/{video_part}+{audio_part}/{fallback_part}"
    return f"{video_part}+{audio_part}/{fallback_part}"


def pick_format_under_size(formats: list, max_size_bytes: int | None) -> dict:
    """Pick the highest-quality video format whose *estimated total*
    size (video + best available audio, or a combined stream's own size)
    fits under max_size_bytes.

    Returns a dict with:

        format_id        chosen format id, or None when nothing fits
        needs_audio      True when the caller must add "+bestaudio"
        estimated_size   bytes, or 0 when unknown
        cap_enforced     True when every contributing size was known
        warning          "" on success, else a short user-facing string

    Policy notes:

      * Best-to-worst by height, then fps, then tbr. A 4K stream that
        doesn't fit falls to 1440p, then 1080p, and so on.

      * A candidate whose size is *unknown* is treated as fitting (with
        cap_enforced=False and a warning), because yt-dlp's own size
        estimates are sometimes missing and refusing to download anything
        is worse than downloading a stream that *might* exceed the cap.

      * Returns format_id=None (with a warning) when no candidate fits.
        The caller is expected to surface the warning to the user rather
        than silently downloading something over the cap.
    """
    if not max_size_bytes:
        return {
            "format_id": None,
            "needs_audio": False,
            "estimated_size": 0,
            "cap_enforced": True,
            "warning": "",
        }

    video_formats = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("height")]
    if not video_formats:
        return {
            "format_id": None,
            "needs_audio": False,
            "estimated_size": 0,
            "cap_enforced": False,
            "warning": "No video formats available to cap.",
        }

    video_formats.sort(
        key=lambda f: (
            -(f.get("height") or 0),
            -(f.get("fps") or 0),
            -(f.get("tbr") or f.get("vbr") or 0),
        )
    )

    audio_formats = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    best_audio_size = max(
        (f.get("filesize") or f.get("filesize_approx") or 0 for f in audio_formats),
        default=0,
    )

    for fmt in video_formats:
        has_audio = fmt.get("acodec") not in (None, "none")
        v_size = fmt.get("filesize") or fmt.get("filesize_approx") or 0

        if v_size == 0:
            # Unknown size: include, but flag that the cap isn't enforced.
            return {
                "format_id": fmt["format_id"],
                "needs_audio": not has_audio,
                "estimated_size": 0,
                "cap_enforced": False,
                "warning": ("Some formats have no size information; the size cap may not be enforced."),
            }

        if has_audio:
            total = v_size
            cap_enforced = True
        else:
            total = v_size + best_audio_size
            cap_enforced = best_audio_size > 0

        if total <= max_size_bytes:
            return {
                "format_id": fmt["format_id"],
                "needs_audio": not has_audio,
                "estimated_size": total,
                "cap_enforced": cap_enforced,
                "warning": ""
                if cap_enforced
                else ("The selected format's size is an estimate; the actual download may exceed the cap."),
            }

    return {
        "format_id": None,
        "needs_audio": False,
        "estimated_size": 0,
        "cap_enforced": False,
        "warning": ("No format fits under the requested size cap; the download may exceed it."),
    }


def available_video_bitrate_values(formats: list) -> list:
    """Distinct video bitrates in kb/s, ordered from highest to lowest."""
    values = {
        int(round(float(fmt.get("vbr") or fmt.get("tbr"))))
        for fmt in formats
        if fmt.get("vcodec") not in (None, "none") and (fmt.get("vbr") or fmt.get("tbr"))
    }
    return sorted((value for value in values if value > 0), reverse=True)


def available_fps_values(formats: list) -> list:
    """Distinct FPS values actually present among a video's formats,
    sorted descending - used to populate the friendly FPS filter combo
    with only options that exist for *this* video, not a fixed generic
    list that would mostly be dead ends."""
    values = {int(f["fps"]) for f in formats if f.get("vcodec") not in (None, "none") and f.get("fps")}
    return sorted(values, reverse=True)


def available_vcodec_labels(formats: list) -> list:
    """Distinct simplified video-codec labels present, in a fixed
    sensible order (VCODEC_LABELS) rather than whatever order the
    formats happened to list them in."""
    from core.base import VCODEC_LABELS

    present = {simplify_vcodec(f.get("vcodec")) for f in formats if f.get("vcodec") not in (None, "none")}
    return [label for label in VCODEC_LABELS if label in present]


def available_acodec_labels(formats: list) -> list:
    """Distinct simplified audio-codec labels present among a video's
    audio-bearing formats (video+audio combined, or audio-only)."""
    from core.base import ACODEC_LABELS

    present = set()
    for f in formats:
        family = source_audio_family(f)
        if family == "aac":
            present.add("AAC")
        elif family == "opus":
            present.add("Opus")
        elif family == "vorbis":
            present.add("Vorbis")
        elif family == "mp3":
            present.add("MP3")
    return [label for label in ACODEC_LABELS if label in present]


def build_technical_format_rows(formats: list) -> list:
    """One row per yt-dlp format for the LinkInfoDialog's Formats tab.

    Different from build_format_explorer_rows: that function is for
    *picking* a format in the Explorer, so it collapses video and audio
    codec into a single column. This one keeps them separate so a user
    browsing "what do I actually get with this stream?" can see at a
    glance that, say, format 137 is 1080p/30/avc1/with no audio, while
    format 18 is 360p/30/avc1+aac combined.

    Audio formats still get their own row here (as "Audio only"), which
    is intentional: the audio tab shows the standalone streams in more
    detail, but including them in the formats table too keeps the whole
    picture in one place."""
    rows = []
    for f in formats:
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        has_video = vcodec not in (None, "none")
        has_audio = acodec not in (None, "none")
        if not has_video and not has_audio:
            continue  # storyboard / metadata-only entries

        row_type = "video_audio" if (has_video and has_audio) else ("video" if has_video else "audio")
        height = f.get("height")
        tbr = f.get("tbr") or f.get("vbr") or f.get("abr")
        filesize = f.get("filesize") or f.get("filesize_approx")

        rows.append(
            {
                "format_id": f.get("format_id", ""),
                "type": row_type,
                "resolution": f"{height}p" if height else "—",
                "height": height or 0,
                "fps": int(f["fps"]) if f.get("fps") else None,
                "fps_label": str(int(f["fps"])) if f.get("fps") else "—",
                "vcodec": simplify_vcodec(vcodec) if has_video else "—",
                "vcodec_raw": vcodec or "—",
                "acodec": (
                    {"aac": "AAC", "opus": "Opus", "vorbis": "Vorbis", "mp3": "MP3", "flac": "FLAC", "wav": "WAV"}.get(
                        source_audio_family(f) or ""
                    )
                    or "—"
                )
                if has_audio
                else "—",
                "acodec_raw": acodec or "—",
                "bitrate": int(tbr) if tbr else 0,
                "bitrate_label": format_bitrate(tbr) or "—",
                "size": format_size(filesize) if filesize else "—",
                "filesize": filesize or 0,
                "container": (f.get("ext") or "").upper() or "—",
                "hdr": is_hdr_format(f) if has_video else False,
                "hdr_label": hdr_label(f) if has_video else "",
                "dynamic_range": (f.get("dynamic_range") or "").upper() or "",
            }
        )

    rows.sort(
        key=lambda r: (
            {"video_audio": 0, "video": 1, "audio": 2}[r["type"]],
            -(r["height"] or 0),
            -(r["fps"] or 0),
            -(r["bitrate"] or 0),
        )
    )
    return rows


def build_format_explorer_rows(formats: list) -> list:
    """One row per yt-dlp format, for the Format Explorer table
    (dialogs.FormatExplorerDialog): id/type/resolution/fps/codec/
    bitrate/size/hdr/container, plus whether picking it needs
    "+bestaudio/best" appended (a video-only stream) to actually
    produce playable output. Rows are pre-sorted best-first (by
    resolution, then bitrate) within each type, matching how the
    existing quality dropdowns already order things."""
    rows = []
    for f in formats:
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        has_video = vcodec not in (None, "none")
        has_audio = acodec not in (None, "none")
        if not has_video and not has_audio:
            continue  # a handful of sites list "storyboard"/metadata-only entries with neither
        row_type = "video_audio" if (has_video and has_audio) else ("video" if has_video else "audio")
        height = f.get("height")
        tbr = f.get("tbr") or f.get("vbr") or f.get("abr")
        filesize = f.get("filesize") or f.get("filesize_approx")
        rows.append(
            {
                "format_id": f.get("format_id", ""),
                "type": row_type,
                "resolution": f"{height}p" if height else "—",
                "height": height or 0,
                "fps": int(f["fps"]) if f.get("fps") else None,
                "fps_label": str(int(f["fps"])) if f.get("fps") else "\u2014",
                "vcodec": simplify_vcodec(vcodec) if has_video else "\u2014",
                "acodec": (
                    {"aac": "AAC", "opus": "Opus", "vorbis": "Vorbis", "mp3": "MP3", "flac": "FLAC", "wav": "WAV"}.get(
                        source_audio_family(f) or ""
                    )
                    or "\u2014"
                )
                if has_audio
                else "\u2014",
                "bitrate": format_bitrate(tbr) or "—",
                "bitrate_kbps": int(tbr) if tbr else 0,
                "size": format_size(filesize),
                "size_bytes": int(filesize) if filesize else 0,
                "hdr": is_hdr_format(f) if has_video else False,
                "hdr_label": hdr_label(f) if has_video else "",
                "container": (f.get("ext") or "").upper() or "—",
                "needs_audio": has_video and not has_audio,
                # Item 7: audio details previously only visible in
                # LinkInfoDialog; the Format Explorer now surfaces them too
                # so a user picking a specific audio-only stream can see
                # its channel count and sample rate without leaving the
                # dialog.
                "channels": f.get("audio_channels") if has_audio else None,
                "sample_rate": ((f.get("asr") or f.get("sample_rate")) if has_audio else None),
            }
        )
    rows.sort(
        key=lambda r: (
            {"video_audio": 0, "video": 1, "audio": 2}[r["type"]],
            -(r["height"] or 0),
            -(r["fps"] or 0),
        )
    )
    return rows


def format_selector_for_row(row: dict) -> str:
    """The yt-dlp format string for a Format Explorer row the person
    picked: a video-only row needs "+bestaudio/best" appended to
    actually produce a playable file (mirrors build_video_format_map's
    "needs_audio" handling), a combined or audio-only row is used as-is."""
    fmt_id = row["format_id"]
    return f"{fmt_id}+bestaudio/best" if row.get("needs_audio") else fmt_id


def pick_quality_for_target(available_values: list, target: str) -> str:
    if target == "Best" or target not in VIDEO_QUALITY_PRESETS:
        return "Best" if "Best" in available_values else available_values[0]
    try:
        target_height = int(target.rstrip("p"))
    except ValueError:
        return "Best" if "Best" in available_values else available_values[0]

    heights = []
    for v in available_values:
        if v == "Best":
            continue
        try:
            heights.append(int(v.rstrip("p")))
        except ValueError:
            continue

    at_or_below = [h for h in heights if h <= target_height]
    if at_or_below:
        return f"{max(at_or_below)}p"
    if heights:
        return f"{min(heights)}p"
    return "Best" if "Best" in available_values else available_values[0]


def estimate_video_size(formats: list, quality_value: str) -> float | None:
    def fmt_size(fmt):
        return fmt.get("filesize") or fmt.get("filesize_approx")

    video_only = [f for f in formats if f.get("vcodec") != "none" and f.get("acodec") == "none"]
    combined = [f for f in formats if f.get("vcodec") != "none" and f.get("acodec") != "none"]
    audio_only = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"]

    if quality_value and quality_value != "Best":
        try:
            target_height = int(str(quality_value).rstrip("p"))
        except ValueError:
            target_height = None
        if target_height is not None:
            video_only = [f for f in video_only if (f.get("height") or 0) <= target_height] or video_only
            combined = [f for f in combined if (f.get("height") or 0) <= target_height] or combined

    best_video = max((fmt_size(f) or 0 for f in video_only), default=0)
    best_audio = max((fmt_size(f) or 0 for f in audio_only), default=0)
    best_combined = max((fmt_size(f) or 0 for f in combined), default=0)

    total = best_video + best_audio
    total = max(total, best_combined)
    return total or None


def estimate_playlist_total_size(sample_formats: list, quality_value: str, count: int) -> int | None:
    """Rough total-size estimate for a playlist about to be queued, used
    by main.py's pre-enqueue "dry run" confirmation. Playlist entries
    don't carry their own per-format info before they're actually
    downloaded (only the first video, sampled when the link was
    checked, does) - so this multiplies that one sample's estimated
    size by how many entries will actually be queued. It's a rough
    figure (real videos in the same playlist vary in length/bitrate),
    which is why the confirmation dialog labels it with a "~".
    """
    if count <= 0:
        return None
    per_video = estimate_video_size(sample_formats, quality_value)
    if per_video is None:
        return None
    return int(per_video * count)
