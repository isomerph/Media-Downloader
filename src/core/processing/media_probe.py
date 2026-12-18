"""File inspection and non-destructive metadata editing tools.

Split out of core/processing/media.py; everything here is still importable from core.processing.media."""

import json
import re
import subprocess
from fractions import Fraction

from core.base import tr
from core.system.atomic_file import atomic_open
from core.utils import _subprocess_creation_flags, find_bundled_ffprobe, format_size


def find_ffprobe() -> str | None:
    """Find an ffprobe binary. Delegates to the shared search in
    utils, which covers the project's bin/, ~/Downloads, ~/bin, the
    standard POSIX bin dirs, PATH, and an MD_BIN_DIR override."""
    return find_bundled_ffprobe()


def ffprobe_version() -> str:
    """Return FFprobe's version banner or a clear unavailable/error status."""
    executable = find_ffprobe()
    if not executable:
        return tr("FFprobe not found", "MediaTools")
    try:
        result = subprocess.run(
            [executable, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return tr("FFprobe unavailable: {error}", "MediaTools").format(error=error)
    if result.returncode:
        message = result.stderr.strip() or tr("version check failed", "MediaTools")
        return tr("FFprobe unavailable: {error}", "MediaTools").format(error=message)
    return (result.stdout.splitlines() or [tr("Version unknown", "MediaTools")])[0]


def probe_media_file(path: str) -> dict:
    executable = find_ffprobe()
    if not executable:
        raise RuntimeError(tr("FFprobe was not found. Check the bundled tools or install FFmpeg.", "MediaTools"))
    result = subprocess.run(
        [
            executable,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        **_subprocess_creation_flags(),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or tr("FFprobe could not read this file.", "MediaTools"))
    return json.loads(result.stdout)


def export_probe_json(data: dict, destination: str) -> str:
    """Write the complete FFprobe result to a UTF-8 JSON file."""
    with atomic_open(destination, encoding="utf-8") as output_file:
        json.dump(data, output_file, indent=2, ensure_ascii=False)
        output_file.write("\n")
    return destination


def build_media_inspector_sections(data: dict) -> dict:
    """Build the Media Inspector's focused views from a single FFprobe result."""
    streams = data.get("streams") or []
    format_data = data.get("format") or {}
    video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    subtitle_streams = [stream for stream in streams if stream.get("codec_type") == "subtitle"]

    def stream_text(items: list, empty_message: str) -> str:
        if not items:
            return empty_message
        blocks = []
        for ordinal, stream in enumerate(items, start=1):
            stream_index = stream.get("index", ordinal - 1)
            codec = stream.get("codec_long_name") or stream.get("codec_name") or "Unknown codec"
            title = stream.get("tags", {}).get("title")
            heading = f"Stream {stream_index}: {codec}"
            if title:
                heading += f" — {title}"
            details = {
                key: value
                for key, value in stream.items()
                if key not in {"index", "codec_type", "codec_name", "codec_long_name"}
            }
            blocks.append(f"{heading}\n{json.dumps(details, indent=2, ensure_ascii=False)}")
        return "\n\n".join(blocks)

    metadata_blocks = []
    if format_data.get("tags"):
        metadata_blocks.append(
            "Container metadata\n" + "\n".join(f"{key}: {value}" for key, value in sorted(format_data["tags"].items()))
        )
    for stream in streams:
        tags = stream.get("tags") or {}
        if tags:
            metadata_blocks.append(
                f"Stream {stream.get('index', '?')} metadata\n"
                + "\n".join(f"{key}: {value}" for key, value in sorted(tags.items()))
            )
    for index, chapter in enumerate(data.get("chapters") or [], start=1):
        tags = chapter.get("tags") or {}
        if tags:
            metadata_blocks.append(
                f"Chapter {index} metadata\n" + "\n".join(f"{key}: {value}" for key, value in sorted(tags.items()))
            )

    video_color_streams = []
    for stream in video_streams:
        color_data = {
            key: stream[key]
            for key in (
                "pix_fmt",
                "bits_per_raw_sample",
                "bits_per_sample",
                "color_range",
                "color_space",
                "color_transfer",
                "color_primaries",
            )
            if stream.get(key) not in (None, "")
        }
        hdr_side_data = [
            side_data
            for side_data in stream.get("side_data_list") or []
            if any(
                word in str(side_data.get("side_data_type", "")).casefold()
                for word in ("hdr", "mastering", "content light", "dolby")
            )
        ]
        hdr_tags = {
            key: value
            for key, value in (stream.get("tags") or {}).items()
            if any(word in str(key).casefold() for word in ("hdr", "mastering", "content_light", "dolby"))
        }
        transfer = str(stream.get("color_transfer") or "").casefold()
        if transfer in {"smpte2084", "arib-std-b67"}:
            color_data["HDR transfer function"] = stream["color_transfer"]
        if hdr_side_data:
            color_data["HDR side data"] = hdr_side_data
        if hdr_tags:
            color_data["HDR tags"] = hdr_tags
        video_color_streams.append(
            f"Video stream {stream.get('index', '?')}\n"
            + (json.dumps(color_data, indent=2, ensure_ascii=False) if color_data else "No color/HDR details reported.")
        )

    chapter_blocks = []
    for index, chapter in enumerate(data.get("chapters") or [], start=1):
        tags = chapter.get("tags") or {}
        title = tags.get("title", "")
        heading = f"Chapter {index}" + (f": {title}" if title else "")
        timing = (
            f"Start: {chapter.get('start_time', chapter.get('start', 'Unknown'))}\n"
            f"End: {chapter.get('end_time', chapter.get('end', 'Unknown'))}"
        )
        chapter_blocks.append(heading + "\n" + timing)
        if tags:
            chapter_blocks[-1] += "\nMetadata:\n" + "\n".join(
                f"  {key}: {value}" for key, value in sorted(tags.items())
            )

    container_data = dict(data)
    container_data["streams"] = []
    container_data["chapters"] = []
    sections = {
        "Video": stream_text(video_streams, "No video streams found."),
        "Audio": stream_text(audio_streams, "No audio streams found."),
        "Subtitle": stream_text(subtitle_streams, "No subtitle streams found."),
        "Metadata": "\n\n".join(metadata_blocks) if metadata_blocks else "No metadata tags found.",
        "Chapters": "\n\n".join(chapter_blocks) if chapter_blocks else "No chapters found.",
        "Container": summarize_probe(container_data),
        "HDR / Color": "\n\n".join(video_color_streams)
        if video_color_streams
        else "No video color or HDR information found.",
        "Technical Summary": summarize_probe(data),
    }
    return sections


def export_media_report(sections: dict, destination: str) -> str:
    """Export all Media Inspector views as one UTF-8 plain-text report."""
    with atomic_open(destination, encoding="utf-8") as report_file:
        for title, content in sections.items():
            report_file.write(f"{title}\n{'=' * len(title)}\n{content}\n\n")
    return destination


def summarize_probe(data: dict) -> str:
    fmt = data.get("format") or {}
    tags = fmt.get("tags") or {}
    lines = [
        tr("Container information", "MediaTools"),
        f"File: {fmt.get('filename', 'Unknown')}",
        f"Container: {fmt.get('format_long_name') or fmt.get('format_name') or 'Unknown'}",
        f"Duration: {_duration_text(fmt.get('duration'))}",
        f"Size: {format_size(_safe_int(fmt.get('size'), 0))}",
    ]
    if fmt.get("bit_rate"):
        lines.append(f"Overall bitrate: {_bitrate_text(fmt['bit_rate'])}")
    for key in ("start_time", "probe_score"):
        if fmt.get(key) is not None:
            lines.append(f"{key.replace('_', ' ').title()}: {fmt[key]}")
    if tags:
        lines.append(f"\n{tr('Container metadata', 'MediaTools')}:")
        lines.extend(f"  {key}: {value}" for key, value in sorted(tags.items()))
    for index, stream in enumerate(data.get("streams") or [], start=1):
        kind = stream.get("codec_type", "stream").title()
        stream_index = stream.get("index", index - 1)
        codec = stream.get("codec_long_name") or stream.get("codec_name") or "Unknown codec"
        lines.append(f"\n{kind} stream {stream_index}:")
        lines.append(f"  Codec: {codec}")
        if stream.get("profile"):
            lines.append(f"  Profile: {stream['profile']}")
        if stream.get("bit_rate"):
            lines.append(f"  Bitrate: {_bitrate_text(stream['bit_rate'])}")
        if stream.get("width") and stream.get("height"):
            lines.append(f"  Resolution: {stream['width']} x {stream['height']}")
        fps = _fps_text(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
        if fps:
            lines.append(f"  FPS: {fps}")
        if stream.get("pix_fmt"):
            lines.append(f"  Pixel format: {stream['pix_fmt']}")
        bit_depth = _stream_bit_depth(stream)
        if bit_depth:
            lines.append(f"  Bit depth: {bit_depth}")
        for field_key, label in (
            ("color_space", "Color space"),
            ("color_transfer", "Color transfer"),
            ("color_primaries", "Color primaries"),
        ):
            if stream.get(field_key):
                lines.append(f"  {label}: {stream[field_key]}")
        if stream.get("channels") is not None:
            channel_layout = stream.get("channel_layout")
            channel_text = f"{stream['channels']} channels"
            if channel_layout:
                channel_text += f" ({channel_layout})"
            lines.append(f"  Audio channels: {channel_text}")
        if stream.get("sample_rate"):
            lines.append(f"  Sample rate: {stream['sample_rate']} Hz")
        stream_tags = stream.get("tags") or {}
        if stream_tags:
            lines.append("  Metadata:")
            lines.extend(f"    {key}: {value}" for key, value in sorted(stream_tags.items()))
        hdr_data = []
        for side_data in stream.get("side_data_list") or []:
            side_type = str(side_data.get("side_data_type", ""))
            if any(word in side_type.casefold() for word in ("hdr", "mastering", "content light", "dolby")):
                hdr_data.append(side_data)
        for key, value in stream_tags.items():
            if any(word in str(key).casefold() for word in ("hdr", "mastering", "content_light", "dolby")):
                hdr_data.append({key: value})
        transfer = str(stream.get("color_transfer") or "").casefold()
        if transfer in {"smpte2084", "arib-std-b67"} and not hdr_data:
            hdr_data.append({"HDR transfer function": stream["color_transfer"]})
        if hdr_data:
            lines.append("  HDR metadata:")
            lines.extend(f"    {key}: {value}" for item in hdr_data for key, value in item.items())
    for chapter_index, chapter in enumerate(data.get("chapters") or [], start=1):
        lines.append(f"\nChapter {chapter_index}:")
        lines.append(f"  Start: {chapter.get('start_time', chapter.get('start', 'Unknown'))}")
        lines.append(f"  End: {chapter.get('end_time', chapter.get('end', 'Unknown'))}")
        chapter_tags = chapter.get("tags") or {}
        if chapter_tags:
            lines.extend(f"  {key}: {value}" for key, value in sorted(chapter_tags.items()))
    return "\n".join(lines)


def _bitrate_text(value) -> str:
    try:
        return f"{int(value) / 1000:.0f} kb/s"
    except (TypeError, ValueError):
        return str(value)


def _fps_text(value) -> str:
    if not value or value in ("0/0", "N/A"):
        return ""
    try:
        fps = float(Fraction(str(value)))
    except (ValueError, ZeroDivisionError):
        return str(value)
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def _stream_bit_depth(stream: dict) -> str:
    for key in ("bits_per_raw_sample", "bits_per_sample"):
        value = stream.get(key)
        if value not in (None, "", "0", 0):
            return str(value)
    pixel_format = str(stream.get("pix_fmt") or "")
    match = re.search(r"(?:p|le|be)(10|12|14|16)(?:le|be)?$", pixel_format)
    if match:
        return match.group(1)
    if pixel_format.startswith(("yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p", "nv12", "rgb")):
        return "8"
    return ""


def _safe_int(value, default: int = 0) -> int:
    """M22: best-effort int() for ffprobe fields. Some files report
    'N/A', '' or an opaque string for size/bit_rate; a probe summary
    that raises on that would take the entire Media Inspector down for
    one uncooperative file. Same rationale as _bitrate_text/_fps_text —
    the difference is that those return a formatted string and we want
    a number to feed format_size()."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _duration_text(value) -> str:
    try:
        seconds = max(0, int(float(value)))
    except (TypeError, ValueError, OverflowError):
        return "Unknown"
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
