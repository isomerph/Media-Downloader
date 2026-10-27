"""File inspection and non-destructive metadata editing tools."""

import threading
import json
import hashlib
import os
import re
import csv
import shutil
import stat as stat_module
import subprocess
import time
from fractions import Fraction
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QTextEdit, QFileDialog, QMessageBox, QWidget, QCheckBox,
    QScrollArea, QTabWidget, QApplication,
)

from constants import VERIFY_SCOPE_OPTIONS
from i18n import tr
from utils import (
    find_bundled_ffmpeg, find_bundled_ffprobe, format_size,
    _subprocess_creation_flags,
)
from workers import run_in_background, heavy_pool


def find_ffprobe() -> Optional[str]:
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
            [executable, "-version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return tr("FFprobe unavailable: {error}", "MediaTools").format(error=error)
    if result.returncode:
        message = result.stderr.strip() or tr("version check failed", "MediaTools")
        return tr("FFprobe unavailable: {error}", "MediaTools").format(error=message)
    return (result.stdout.splitlines() or [tr("Version unknown", "MediaTools")])[0]


def find_ffmpeg() -> Optional[str]:
    return find_bundled_ffmpeg() or shutil.which("ffmpeg")


def sha256_file(path: str, chunk_size: int = 1024 * 1024,
                abort_event: Optional[threading.Event] = None) -> str:
    """Return the SHA-256 fingerprint of a file without loading it all
    in memory.

    `abort_event`, when supplied, is checked between chunks. If it's
    set, this raises the same DownloadCancelled the ffmpeg poll loop
    raises, so a cancel click during the hash pass returns promptly
    instead of waiting for a multi-GB read to complete."""
    digest = hashlib.sha256()
    with open(path, "rb") as media_file:
        while True:
            if abort_event is not None and abort_event.is_set():
                from utils import CancelledError
                raise CancelledError("Verification canceled during hashing")
            chunk = media_file.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()
def sha256_head(path: str, head_size: int) -> str:
    """SHA-256 of the first `head_size` bytes of a file (or the whole
    file, if it's shorter than that).

    Used as a cheap pre-filter by find_duplicate_files: two files that
    are byte-identical obviously share their first N bytes, so hashing
    the head is a necessary condition for a duplicate match. Files whose
    heads differ are guaranteed not to be duplicates, and this is a much
    cheaper way to eliminate them than a full read - a 64 KB read on a
    2 GB file vs a 2 GB read.

    Correctness note: because it returns the hash of whatever bytes it
    read, calling it with `head_size >= file_size` returns the file's
    full-content hash. find_duplicate_files relies on that for small
    files - see the HEAD_SIZE branch there."""
    digest = hashlib.sha256()
    remaining = head_size
    with open(path, "rb") as media_file:
        while remaining > 0:
            chunk = media_file.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()

# Size threshold above which find_duplicate_files hashes the head of a
# file before hashing the whole thing. 64 KB is small enough to be
# cheap on every file that reaches this stage, and large enough that
# two files sharing it are very likely the same content. Files at or
# below this size skip the two-stage path entirely (see the size check
# in the second pass) because their "head hash" already IS their full
# hash - hashing twice would read the whole file twice for no gain.
_DUPLICATE_HEAD_BYTES = 64 * 1024


def find_duplicate_files(folder: str, recursive: bool = True) -> dict:
    """Find repeated basenames and byte-identical files under a folder.

    Three passes, cheapest first - the previous implementation hashed
    every file in the tree regardless of size, which on a media library
    meant reading and SHA-256ing gigabytes of data whose sizes already
    proved they couldn't be duplicates:

      1. lstat pass - one syscall per entry. Records size and (dev, ino)
         for each regular file, and builds the "same filename" grouping.
         Symlinks and non-regular files are skipped (see below).
      2. Size-grouping pass - in-memory. Files with a unique size can't
         be duplicates and are dropped without ever being opened. Within
         a size group, hardlinks (same dev+ino) are collapsed to a single
         representative so two directory entries for the same physical
         file aren't reported as content duplicates.
      3. Hash pass - only 2+-member size groups reach this. Files above
         _DUPLICATE_HEAD_BYTES are pre-filtered by a hash of their first
         64 KB; only files whose heads match get their whole contents
         hashed. Files at or below that size go straight to a full hash
         (the head hash would cover the same bytes, so two reads of the
         same small file would be wasted).

    Symlinks are skipped entirely. The old code called `path.is_file()`,
    which follows symlinks - so a symlink and its target were reported
    as "duplicates of each other", and two symlinks pointing at the same
    file were reported as duplicates too. Neither is a duplicate; both
    are the same file under different names. Skipping them also avoids
    the case where a symlink loop makes rglob walk in circles.

    The result intentionally reports filename matches separately from
    content matches: equal names are only a hint, while equal SHA-256
    fingerprints mean the files are byte-identical to each other.
    """
    root = Path(folder)
    if not root.is_dir():
        raise ValueError(tr("Choose an existing folder to scan.", "MediaTools"))

    paths = root.rglob("*") if recursive else root.iterdir()

    by_name: dict = {}
    by_size: dict = {}
    unreadable: list = []

    # -- Pass 1: lstat every entry ---------------------------------------
    #
    # os.lstat, not path.stat(): we need the file's own type and size,
    # not its target's. Doing it in one call avoids the two-syscall
    # (is_symlink + stat) sequence Path's helpers would produce, which
    # matters when the tree has tens of thousands of entries.
    for path in paths:
        try:
            file_stat = os.lstat(path)
        except OSError as error:
            unreadable.append({"path": str(path), "error": str(error)})
            continue

        if stat_module.S_ISLNK(file_stat.st_mode):
            # A symlink is not itself a duplicate - see docstring.
            continue
        if not stat_module.S_ISREG(file_stat.st_mode):
            # Directories, sockets, devices, fifos: nothing to hash.
            continue
        if path.suffix.lower() in {".part", ".ytdl", ".aria2", ".tmp"}:
            continue

        by_name.setdefault(path.name.casefold(), []).append(str(path))
        by_size.setdefault(file_stat.st_size, []).append(
            (str(path), file_stat.st_dev, file_stat.st_ino),
        )

    # -- Pass 2 + 3: size groups, then hashes ----------------------------
    by_hash: dict = {}
    for size, entries in by_size.items():
        if len(entries) < 2:
            # A unique file size rules out ever being a content duplicate.
            # This is where the old implementation spent most of its time:
            # a typical media folder is full of files with unique sizes,
            # and it hashed every one of them.
            continue

        # Collapse hardlinks. Two directory entries with the same
        # (st_dev, st_ino) are the same physical file, so reporting them
        # as content "duplicates" of each other is misleading - they
        # occupy one file's worth of disk, which is the thing a
        # duplicate-finder is usually trying to reclaim.
        #
        # ino == 0 is treated as "no inode information available" - some
        # filesystems report 0 rather than a real inode, and on those we
        # can't do the dedup. Erring on the side of "don't collapse" is
        # the safe choice: the worst case is the old behaviour.
        seen_inodes: set = set()
        candidates: list = []
        for path_str, dev, ino in entries:
            if ino != 0:
                inode_key = (dev, ino)
                if inode_key in seen_inodes:
                    continue
                seen_inodes.add(inode_key)
            candidates.append(path_str)

        if len(candidates) < 2:
            # Every "duplicate" was a hardlink to the same file.
            continue

        if size <= _DUPLICATE_HEAD_BYTES:
            # Small file: the head hash would be the full hash anyway,
            # so two-stage hashing would just read the file twice. Hash
            # each candidate once and be done.
            for path_str in candidates:
                try:
                    fingerprint = sha256_file(path_str)
                except OSError as error:
                    unreadable.append({"path": path_str, "error": str(error)})
                    continue
                by_hash.setdefault(fingerprint, []).append(path_str)
            continue

        # Large file: head-hash first. Two files whose first 64 KB
        # differ cannot be identical, so the full-content hash is only
        # needed for the subgroup whose heads matched. On a folder full
        # of similar-sized-but-not-identical files (different encodes of
        # the same source, say), this eliminates most of the read work
        # the old implementation always paid.
        by_head: dict = {}
        for path_str in candidates:
            try:
                head_hash = sha256_head(path_str, _DUPLICATE_HEAD_BYTES)
            except OSError as error:
                unreadable.append({"path": path_str, "error": str(error)})
                continue
            by_head.setdefault(head_hash, []).append(path_str)

        for head_paths in by_head.values():
            if len(head_paths) < 2:
                continue
            for path_str in head_paths:
                try:
                    fingerprint = sha256_file(path_str)
                except OSError as error:
                    unreadable.append({"path": path_str, "error": str(error)})
                    continue
                by_hash.setdefault(fingerprint, []).append(path_str)

    # -- Assemble the result (unchanged shape) ---------------------------
    groups = [
        {"kind": "filename", "files": sorted(files)}
        for files in by_name.values() if len(files) > 1
    ]
    groups.extend(
        {"kind": "content", "sha256": fingerprint, "files": sorted(files)}
        for fingerprint, files in by_hash.items() if len(files) > 1
    )
    groups.sort(key=lambda group: (group["kind"], group["files"][0].casefold()))
    return {"groups": groups, "unreadable": unreadable}

# Matches exactly one of the documented metadata placeholders, and
# nothing else. Any other brace-containing text in a tag value - a
# song title like "Song {Live}", a pasted fragment like "{stem.x}",
# an ordinal like "{0}" - is user content and is deliberately left
# alone. The previous implementation used str.format_map, which
# treated every brace as a format field: "{Live}" raised KeyError and
# was reported as a bogus "Invalid metadata template", while
# "{stem.x}" and "{0}" raised AttributeError / IndexError that
# _save_copy didn't catch at all (its except clause only listed
# ValueError), so a tag value with a stray dot in it crashed the
# metadata write with a raw traceback instead of saving the file.
_METADATA_PLACEHOLDER_RE = re.compile(r"\{(stem|filename|index)\}")


def render_metadata_template(metadata: dict, source: str, index: int = 1) -> dict:
    """Expand the documented per-file placeholders in metadata values.

    Only three placeholders are recognized, and only in their exact
    form: {stem}, {filename}, {index}. Every other brace-containing
    sequence in a tag value is preserved verbatim, so ordinary text
    containing braces round-trips through the editor unchanged.

    A regex is used rather than string.Template because the app's
    documented syntax is "{name}", not "$name" - switching would
    silently break every template users had already saved. The regex
    also keeps the substitution deterministic: replacing "{stem}" in
    a value that also contains, say, "{stem.x}" only substitutes the
    exact match, never the longer sequence.
    """
    source_path = Path(source)
    values = {
        "filename": source_path.name,
        "stem": source_path.stem,
        "index": str(index),
    }

    def substitute(value) -> str:
        # str() for the same reason the old code had it: values
        # coming off the editor are strings, but the batch path can
        # in principle receive a non-str from a caller, and coercing
        # here keeps the contract "returns a dict of str -> str".
        return _METADATA_PLACEHOLDER_RE.sub(
            lambda match: values[match.group(1)], str(value),
        )

    return {key: substitute(value) for key, value in metadata.items()}

def probe_media_file(path: str) -> dict:
    executable = find_ffprobe()
    if not executable:
        raise RuntimeError(tr("FFprobe was not found. Check the bundled tools or install FFmpeg.", "MediaTools"))
    result = subprocess.run(
        [
            executable, "-v", "error", "-show_format", "-show_streams",
            "-show_chapters", "-of", "json", path,
        ],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=90,
        **_subprocess_creation_flags(),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or tr("FFprobe could not read this file.", "MediaTools"))
    return json.loads(result.stdout)


def export_probe_json(data: dict, destination: str) -> str:
    """Write the complete FFprobe result to a UTF-8 JSON file."""
    with open(destination, "w", encoding="utf-8") as output_file:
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
                key: value for key, value in stream.items()
                if key not in {"index", "codec_type", "codec_name", "codec_long_name"}
            }
            blocks.append(f"{heading}\n{json.dumps(details, indent=2, ensure_ascii=False)}")
        return "\n\n".join(blocks)

    metadata_blocks = []
    if format_data.get("tags"):
        metadata_blocks.append(
            "Container metadata\n"
            + "\n".join(f"{key}: {value}" for key, value in sorted(format_data["tags"].items()))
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
                f"Chapter {index} metadata\n"
                + "\n".join(f"{key}: {value}" for key, value in sorted(tags.items()))
            )

    video_color_streams = []
    for stream in video_streams:
        color_data = {
            key: stream[key]
            for key in (
                "pix_fmt", "bits_per_raw_sample", "bits_per_sample",
                "color_range", "color_space", "color_transfer", "color_primaries",
            )
            if stream.get(key) not in (None, "")
        }
        hdr_side_data = [
            side_data for side_data in stream.get("side_data_list") or []
            if any(
                word in str(side_data.get("side_data_type", "")).casefold()
                for word in ("hdr", "mastering", "content light", "dolby")
            )
        ]
        hdr_tags = {
            key: value for key, value in (stream.get("tags") or {}).items()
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
        "HDR / Color": "\n\n".join(video_color_streams) if video_color_streams else "No video color or HDR information found.",
        "Technical Summary": summarize_probe(data),
    }
    return sections


def export_media_report(sections: dict, destination: str) -> str:
    """Export all Media Inspector views as one UTF-8 plain-text report."""
    with open(destination, "w", encoding="utf-8") as report_file:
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
        for field, label in (
            ("color_space", "Color space"),
            ("color_transfer", "Color transfer"),
            ("color_primaries", "Color primaries"),
        ):
            if stream.get(field):
                lines.append(f"  {label}: {stream[field]}")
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
            lines.extend(
                f"    {key}: {value}"
                for item in hdr_data
                for key, value in item.items()
            )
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
    if pixel_format.startswith(("yuv420p", "yuv422p", "yuv444p", "nv12", "rgb")):
        return "8"
    return ""


METADATA_FIELDS = (
    ("title", "title", "Title"),
    ("artist", "artist", "Artist"),
    ("album", "album", "Album"),
    ("genre", "genre", "Genre"),
    ("year", "date", "Year"),
    ("track_number", "track", "Track number"),
    ("disc_number", "disc", "Disc number"),
    ("album_artist", "album_artist", "Album artist"),
    ("composer", "composer", "Composer"),
    ("comment", "comment", "Comment"),
    ("description", "description", "Description"),
    ("copyright", "copyright", "Copyright"),
    ("publisher", "publisher", "Publisher"),
)


def extract_standard_metadata(data: dict) -> dict:
    """Return recognized tags using the editor's stable field names."""
    fmt = data.get("format") or {}
    normalized = {
        str(key).casefold().replace("-", "_"): str(value)
        for key, value in (fmt.get("tags") or {}).items()
    }
    streams = data.get("streams") or []
    streams = sorted(streams, key=lambda stream: stream.get("codec_type") != "audio")
    for stream in streams:
        for key, value in (stream.get("tags") or {}).items():
            normalized.setdefault(
                str(key).casefold().replace("-", "_"), str(value)
            )
    aliases = {
        "year": ("date", "year", "tdrc", "tyer"),
        "track_number": ("track", "tracknumber", "track_number", "trkn"),
        "disc_number": ("disc", "discnumber", "disc_number", "tpos"),
        "album_artist": ("album_artist", "albumartist", "aart", "tpe2"),
        "artist": ("artist", "author", "tpe1"),
        "title": ("title", "tit2"),
        "album": ("album", "talb"),
        "genre": ("genre", "tcon"),
        "composer": ("composer", "tcom"),
        "comment": ("comment", "description_comment", "comm"),
        "description": ("description", "synopsis"),
        "copyright": ("copyright", "tcop"),
        "publisher": ("publisher", "label", "tpub"),
    }
    result = {}
    for field, _tag_name, _label in METADATA_FIELDS:
        value = next((normalized[key] for key in aliases[field] if normalized.get(key)), "")
        result[field] = value
    return result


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
    except (TypeError, ValueError):
        return "Unknown"
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class _MediaFileDialog(QDialog):
    def __init__(self, title: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(700, 520)
        self.setMinimumSize(580, 400)

        layout = QVBoxLayout(self)
        file_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(tr("Choose a media file...", "MediaTools"))
        file_row.addWidget(self.path_edit, 1)
        browse = QPushButton(tr("Browse...", "MediaTools"))
        browse.clicked.connect(self._browse_input)
        file_row.addWidget(browse)
        layout.addLayout(file_row)

        self.run_button = QPushButton(tr("Inspect", "MediaTools"))
        self.run_button.setProperty("variant", "accent")
        self.run_button.clicked.connect(self._run)
        layout.addWidget(self.run_button, 0)

        self.output = QTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output, 1)
        # L10: defer-free on close. Subclasses (MediaInspectorDialog,
        # FFprobeDialog) and this base are all exec()'d from the Tools
        # page repeatedly; without this they accumulate as children of
        # the main window for the rest of the session. deleteLater is
        # deferred one event-loop tick, so callers that read state
        # immediately after exec() still work.
        self.finished.connect(self.deleteLater)

    def _browse_input(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Select media file", "MediaTools"))
        if path:
            self.path_edit.setText(path)

    def _run(self) -> bool:
        """Dispatches a background probe. Returns True if a probe was
        actually started, False on validation failure.

        L12: the return value lets MediaInspectorDialog add its
        loading tab only after validation succeeds, instead of
        leaving a permanent fake loading tab on a bad path. Before
        this, the inspector added the tab unconditionally, then
        super()._run() showed the warning and returned without
        touching self.tabs - so the tab survived and there was no
        visible way to recover except typing a valid path."""
        path = self.path_edit.text().strip()
        if not path or not Path(path).is_file():
            QMessageBox.warning(self, tr("Media file required", "MediaTools"), tr("Choose an existing media file.", "MediaTools"))
            return False
        self.run_button.setEnabled(False)
        self.output.setPlainText(tr("Reading media streams...", "MediaTools"))
        run_in_background(
            probe_media_file, path,
            on_done=self._show_result,
            on_error=self._show_error,
            pool=heavy_pool,
        )
        return True
    
    def _show_result(self, data: dict) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(self._format_result(data))

    def _show_error(self, message: str) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(tr("Inspection failed:\n{error}", "MediaTools").format(error=message))

    def _format_result(self, data: dict) -> str:
        raise NotImplementedError


class MediaInspectorDialog(_MediaFileDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(tr("Media Inspector", "MediaTools"), parent)
        self.inspector_sections = {}
        layout = self.layout()
        layout.removeWidget(self.output)
        self.output.hide()

        self.tabs = QTabWidget()
        layout.insertWidget(2, self.tabs, 1)
        self.copy_button = QPushButton(tr("Copy technical information", "MediaTools"))
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy_technical_information)
        self.export_button = QPushButton(tr("Export media report...", "MediaTools"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_media_report)
        action_row = QHBoxLayout()
        action_row.addWidget(self.copy_button)
        action_row.addWidget(self.export_button)
        action_row.addStretch(1)
        layout.insertLayout(3, action_row)
        self.path_edit.textChanged.connect(self._invalidate_report)

    def _invalidate_report(self, _text: str) -> None:
        self.inspector_sections = {}
        self.copy_button.setEnabled(False)
        self.export_button.setEnabled(False)

    def _clear_inspector_tabs(self) -> None:
        while self.tabs.count():
            page = self.tabs.widget(0)
            self.tabs.removeTab(0)
            page.deleteLater()

    def _run(self) -> None:
        self._invalidate_report(self.path_edit.text())
        self._clear_inspector_tabs()
        # L12: only add the "Reading..." tab if validation actually
        # passed. super()._run() is where the file path is checked;
        # adding the tab before that check left a permanent fake
        # loading state on a missing file - the warning was shown,
        # super()._run() returned early without touching self.tabs,
        # and copy/export stayed disabled with no visible way to
        # recover except typing a valid path.
        if not super()._run():
            return
        loading = QTextEdit()
        loading.setReadOnly(True)
        loading.setPlainText(tr("Reading media streams...", "MediaTools"))
        self.tabs.addTab(loading, tr("Technical Summary", "MediaTools"))

    def _show_result(self, data: dict) -> None:
        self.run_button.setEnabled(True)
        self.inspector_sections = build_media_inspector_sections(data)
        self._clear_inspector_tabs()
        for title, content in self.inspector_sections.items():
            view = QTextEdit()
            view.setReadOnly(True)
            view.setLineWrapMode(QTextEdit.NoWrap)
            view.setPlainText(content)
            self.tabs.addTab(view, tr(title, "MediaTools"))
        self.copy_button.setEnabled(True)
        self.export_button.setEnabled(True)

    def _show_error(self, message: str) -> None:
        self.inspector_sections = {}
        self.copy_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.run_button.setEnabled(True)
        self._clear_inspector_tabs()
        error_view = QTextEdit()
        error_view.setReadOnly(True)
        error_view.setPlainText(
            tr("Inspection failed:\n{error}", "MediaTools").format(error=message)
        )
        self.tabs.addTab(error_view, tr("Technical Summary", "MediaTools"))

    def _copy_technical_information(self) -> None:
        summary = self.inspector_sections.get("Technical Summary")
        if summary:
            QApplication.clipboard().setText(summary)

    def _export_media_report(self) -> None:
        if not self.inspector_sections:
            return
        source = Path(self.path_edit.text().strip())
        default_path = str(source.with_suffix(".media-report.txt"))
        destination, _ = QFileDialog.getSaveFileName(
            self, tr("Export media report", "MediaTools"), default_path,
            tr("Text files (*.txt);;All files (*)", "MediaTools"),
        )
        if not destination:
            return
        try:
            export_media_report(self.inspector_sections, destination)
        except OSError as error:
            QMessageBox.critical(self, tr("Export media report", "MediaTools"), str(error))
            return
        self.output.setPlainText(
            tr("Media report exported to:\n{path}", "MediaTools").format(path=destination)
        )

    def _format_result(self, data: dict) -> str:
        return summarize_probe(data)


class FFprobeDialog(_MediaFileDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(tr("FFprobe", "MediaTools"), parent)
        self.run_button.setText(tr("Read probe data", "MediaTools"))
        self.probe_data = None

        self.version_label = QLabel()
        self.version_label.setProperty("role", "muted")
        self.version_label.setWordWrap(True)
        self.version_label.setText(ffprobe_version())
        self.layout().insertWidget(1, self.version_label)

        self.export_button = QPushButton(tr("Export JSON...", "MediaTools"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_json)
        self.layout().insertWidget(3, self.export_button)
        self.path_edit.textChanged.connect(self._invalidate_probe_data)

    def _invalidate_probe_data(self, _text: str) -> None:
        self.probe_data = None
        self.export_button.setEnabled(False)

    def _run(self) -> None:
        self._invalidate_probe_data(self.path_edit.text())
        super()._run()

    def _show_result(self, data: dict) -> None:
        self.probe_data = data
        self.export_button.setEnabled(True)
        super()._show_result(data)

    def _show_error(self, message: str) -> None:
        self._invalidate_probe_data(self.path_edit.text())
        super()._show_error(message)

    def _export_json(self) -> None:
        if self.probe_data is None:
            return
        source = Path(self.path_edit.text().strip())
        default_path = str(source.with_suffix(".ffprobe.json"))
        destination, _ = QFileDialog.getSaveFileName(
            self, tr("Export FFprobe JSON", "MediaTools"), default_path,
            tr("JSON files (*.json)", "MediaTools"),
        )
        if not destination:
            return
        try:
            export_probe_json(self.probe_data, destination)
        except OSError as error:
            QMessageBox.critical(
                self, tr("Export FFprobe JSON", "MediaTools"), str(error),
            )
            return
        self.output.setPlainText(
            tr("FFprobe JSON exported to:\n{path}", "MediaTools").format(path=destination)
            + "\n\n" + self._format_result(self.probe_data)
        )

    def _format_result(self, data: dict) -> str:
        return json.dumps(data, indent=2, ensure_ascii=False)


def write_metadata_copy(source: str, destination: str, metadata: dict,
                        replace_existing: bool = False,
                        preserve_metadata: bool = True) -> str:
    executable = find_ffmpeg()
    if not executable:
        raise RuntimeError(tr("FFmpeg was not found. Check the bundled tools or install FFmpeg.", "MediaTools"))
    if not Path(source).is_file():
        raise ValueError(tr("Choose an existing source file.", "MediaTools"))
    if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
        raise ValueError(tr("Choose a different output file to preserve the original.", "MediaTools"))
    metadata_map = "0" if preserve_metadata else "-1"
    command = [
        executable, "-hide_banner", "-y" if replace_existing else "-n",
        "-i", source, "-map", "0", "-map_metadata", metadata_map,
        "-map_metadata:s", f"{metadata_map}:s" if preserve_metadata else "-1",
        "-map_chapters", metadata_map, "-c", "copy",
    ]
    command.extend(
        arg for key, value in metadata.items() if value.strip()
        for arg in ("-metadata", f"{key}={value.strip()}")
    )
    command.append(destination)
    result = subprocess.run(
        command, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600,
        **_subprocess_creation_flags(),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-3000:] or tr("FFmpeg could not write the output file.", "MediaTools"))
    return destination


def write_metadata_copies(sources: list, output_folder: str, metadata: dict,
                          replace_existing: bool = False,
                          preserve_metadata: bool = True) -> list:
    """Write one non-destructive metadata copy per source and report each result."""
    destination_root = Path(output_folder)
    if not destination_root.is_dir():
        raise ValueError(tr("Choose an existing output folder for batch editing.", "MediaTools"))
    results = []
    used_names = set()
    for index, source in enumerate(sources, start=1):
        source_path = Path(source)
        base_name = f"{source_path.stem}_metadata"
        candidate = destination_root / f"{base_name}{source_path.suffix}"
        counter = 2
        while candidate.name.casefold() in used_names:
            candidate = destination_root / f"{base_name}_{counter}{source_path.suffix}"
            counter += 1
        used_names.add(candidate.name.casefold())
        if candidate.exists() and not replace_existing:
            results.append({"source": str(source_path), "status": "skipped", "path": str(candidate)})
            continue
        try:
            values = render_metadata_template(metadata, str(source_path), index)
            write_metadata_copy(
                str(source_path), str(candidate), values,
                replace_existing=replace_existing,
                preserve_metadata=preserve_metadata,
            )
            results.append({"source": str(source_path), "status": "written", "path": str(candidate)})
        except (OSError, RuntimeError, ValueError) as error:
            results.append({"source": str(source_path), "status": "failed", "path": str(candidate), "error": str(error)})
    return results


def _probe_container_duration(path: str) -> Optional[float]:
    """Return the container's declared duration in seconds, or None
    when it can't be determined.

    Uses a minimal ffprobe -show_entries query rather than the full
    probe_media_file, because this runs on the verification path where
    a file has just been downloaded and latency matters. Failure (no
    ffprobe, unparseable output, non-zero exit) is not an error - the
    caller treats None as "cannot check for truncation" and falls back
    to "decode succeeded = pass".

    Broad except is deliberate. A test may have patched
    media_tools.subprocess.Popen to a fake that subprocess.run can't
    work with; that shouldn't crash verification."""
    try:
        executable = find_ffprobe()
        if not executable:
            return None
        result = subprocess.run(
            [
                executable, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            **_subprocess_creation_flags(),
        )
    except Exception:  # noqa: BLE001 - never let an ffprobe failure crash verification
        return None
    if result.returncode != 0:
        return None
    try:
        value = float(result.stdout.strip())
    except (ValueError, AttributeError):
        return None
    return value if value > 0 else None


def _parse_decoded_duration_us(stdout: str) -> Optional[float]:
    """Extract the last `out_time_us=N` from ffmpeg's `-progress`
    output and return it in seconds, or None when no progress block
    was seen.

    ffmpeg emits periodic progress blocks on stdout when started with
    `-progress pipe:1`; each block ends with `progress=continue` (or
    `progress=end` on exit). The last block's `out_time_us` value is
    how far into the file ffmpeg actually decoded - which, for a
    truncated file, is where the readable data ran out.

    `out_time_us` is microseconds. `out_time_ms` is also microseconds
    despite the name (historical ffmpeg quirk); preferring the
    explicit `_us` field avoids having to remember that."""
    if not isinstance(stdout, str):
        return None
    latest_us = None
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("out_time_us="):
            value = line[len("out_time_us="):].strip()
            try:
                latest_us = int(value)
            except ValueError:
                continue
    if latest_us is None or latest_us <= 0:
        return None
    return latest_us / 1_000_000.0


def verify_media_file(path: str, abort_event: Optional[threading.Event] = None) -> dict:
    """Decode a completed media file and return its local SHA-256 fingerprint.

    A successful decode is a readability check, not proof that the
    download matches a trusted publisher checksum. The SHA-256 is useful
    only as a local fingerprint unless compared with a separately trusted
    digest.

    Two independent failure modes are checked:

      * `-xerror -err_detect explode` make ffmpeg exit non-zero on the
        first decode error, so a file whose bytes are corrupt anywhere
        in the middle of the stream is caught when ffmpeg's return code
        is inspected.

      * The container's declared duration (via ffprobe) is compared to
        the duration ffmpeg actually decoded (via `-progress pipe:1`).
        A file that was truncated at a packet boundary decodes cleanly
        up to the cut and then exits 0, so the return-code check alone
        would pass it. The duration comparison catches it: the decoded
        position is significantly short of the container's declared
        runtime.

    The tolerance is `max(1.0s, 2% of container duration)`. Some
    slack is required because a container duration is often a rounded
    value and some codecs stop a frame or two early; a truncated
    download, by contrast, is missing seconds-to-minutes of content,
    well past the tolerance.

    `abort_event`: an optional threading.Event. When set, the running
    ffmpeg decode is terminated within ~250ms and the result carries
    `aborted: True` instead of a decode error. QueueManager threads this
    through so a user's Cancel or Pause click during the (potentially
    long) verification pass actually does something - the previous
    `subprocess.run` call blocked until ffmpeg exited on its own,
    ignoring the click entirely.

    The 30-minute wall-clock timeout is preserved from the old
    subprocess.run call and enforced manually inside the poll loop."""
    media_path = Path(path)
    if not media_path.is_file():
        return {"available": False, "ok": False, "error": tr("The completed file could not be found for verification.", "MediaTools")}
    try:
        size = media_path.stat().st_size
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}
    if size <= 0:
        return {"available": True, "ok": False, "error": tr("The downloaded file is empty.", "MediaTools")}

    executable = find_ffmpeg()
    if not executable:
        return {"available": False, "ok": False, "error": tr("FFmpeg was not found; media verification could not run.", "MediaTools")}
    command = [
        executable, "-nostdin", "-hide_banner", "-v", "error", "-xerror",
        "-err_detect", "explode",
        # Machine-readable progress on stdout. Without this ffmpeg
        # writes nothing on stdout and the truncation check below has
        # no way to know how far into the file the decode actually got.
        # The poll loop already drains stdout via communicate(), so the
        # pipe can't fill up and block ffmpeg.
        "-progress", "pipe:1",
        "-i", str(media_path),
        "-map", "0:v?", "-map", "0:a?", "-f", "null", "-",
    ]

    # Popen + a poll loop instead of subprocess.run: run() blocks until
    # the subprocess exits and offers no interruption hook, so a cancel
    # click during a 30-minute decode would do nothing until ffmpeg
    # finished on its own. Polling communicate() every 250ms lets us
    # notice the abort event within a quarter second and terminate
    # ffmpeg. communicate() is designed to be retried after
    # TimeoutExpired - its internal buffers keep accumulating, so
    # retrying doesn't lose output.
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            **_subprocess_creation_flags(),
        )
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}

    timeout_seconds = 1800
    started_at = time.monotonic()
    stderr = ""
    try:
        while True:
            if abort_event is not None and abort_event.is_set():
                # Kill ffmpeg and drain its pipes so nothing leaks.
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.communicate(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                return {
                    "available": True, "ok": False, "aborted": True,
                    "error": tr("Verification was canceled.", "MediaTools"),
                }
            if time.monotonic() - started_at > timeout_seconds:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.communicate(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                return {"available": False, "ok": False, "error": tr("Verification timed out.", "MediaTools")}
            try:
                # Renamed from _stdout: the progress output now has a
                # use beyond "discard it" - see the truncation check
                # after the returncode test below.
                stdout, stderr = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                # Expected: keep looping so the abort check runs again.
                continue
    except Exception as error:  # noqa: BLE001 - never let verification crash the queue
        try:
            process.kill()
        except OSError:
            pass
        return {"available": False, "ok": False, "error": str(error)}

    if process.returncode:
        return {
            "available": True, "ok": False,
            "error": (stderr or "").strip()[-3000:] or tr("FFmpeg reported a media decode error.", "MediaTools"),
        }

    # Truncation check. A file cut at a packet boundary decodes cleanly
    # to the cut and exits 0, so the return-code gate above treats it
    # as a successful verification. Comparing the decoded position to
    # the container's declared duration catches it.
    #
    # Both sides are best-effort: when either is unavailable (no
    # ffprobe, no progress output), the check is skipped rather than
    # failing the verification. That keeps a stripped-down environment
    # (or a future ffmpeg version that changes the progress format)
    # from turning a working decode into a "failed" result.
    #
    # Runs before the hash because the hash is the expensive part - if
    # the file is truncated, we want to bail out without reading
    # gigabytes of bytes that we already know are wrong.
    container_duration = _probe_container_duration(str(media_path))
    decoded_duration = _parse_decoded_duration_us(stdout)
    if container_duration is not None and decoded_duration is not None:
        tolerance = max(1.0, container_duration * 0.02)
        if decoded_duration < container_duration - tolerance:
            return {
                "available": True, "ok": False,
                "error": tr(
                    "Decode ended early: only {decoded:.1f}s of a "
                    "{container:.1f}s file was readable. The download "
                    "appears to be truncated.",
                    "MediaTools",
                ).format(
                    decoded=decoded_duration, container=container_duration,
                ),
            }

    try:
        fingerprint = sha256_file(str(media_path), abort_event=abort_event)
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}
    except Exception:
        # The abort between chunks raises DownloadCancelled (or the
        # fallback CancelledError) - route that to the same aborted
        # result shape as the ffmpeg poll loop, so the QueueManager
        # sees one consistent signal no matter which phase was
        # canceled. Any other exception is a genuine failure and
        # bubbles as "unavailable" rather than pretending it was a
        # clean cancel.
        if abort_event is not None and abort_event.is_set():
            return {
                "available": True, "ok": False, "aborted": True,
                "error": tr("Verification was canceled.", "MediaTools"),
            }
        raise
    if abort_event is not None and abort_event.is_set():
        return {
            "available": True, "ok": False, "aborted": True,
            "error": tr("Verification was canceled.", "MediaTools"),
        }
    return {"available": True, "ok": True, "sha256": fingerprint, "size": size}


# ---------------------------------------------------------------------------
# Verification history, automatic rules, and reports
# ---------------------------------------------------------------------------

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v", ".ts", ".wmv"}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav", ".wma"}
VERIFY_SCOPES = tuple(VERIFY_SCOPE_OPTIONS)
VERIFICATION_HISTORY_LIMIT = 20
VERIFICATION_STATUS_LABELS = {
    "passed": "Passed", "failed": "Failed", "unavailable": "Could not run",
    "skipped": "Skipped by rule", "running": "Running",
}


def verification_rules_from_settings(settings: dict) -> dict:
    """Normalize the automatic-verification settings into one rules dict."""
    max_size = settings.get("auto_verify_max_size_mb", 0)
    scope = settings.get("auto_verify_scope", VERIFY_SCOPES[0])
    return {
        "enabled": bool(settings.get("auto_verify_enabled", True)),
        "max_size_mb": max_size if isinstance(max_size, int) and max_size >= 0 else 0,
        "scope": scope if scope in VERIFY_SCOPES else VERIFY_SCOPES[0],
    }


def should_auto_verify(rules: dict, file_path: str, size_bytes: Optional[int] = None) -> tuple:
    """Return (True, "") when a finished download should be verified, else
    (False, reason) explaining which rule skipped it."""
    if not rules.get("enabled", True):
        return False, tr("Automatic verification is turned off.", "MediaTools")
    extension = Path(file_path).suffix.lower()
    scope = rules.get("scope", VERIFY_SCOPES[0])
    if scope == "Video only" and extension not in VIDEO_EXTENSIONS:
        return False, tr("Skipped by rule: only video files are verified.", "MediaTools")
    if scope == "Audio only" and extension not in AUDIO_EXTENSIONS:
        return False, tr("Skipped by rule: only audio files are verified.", "MediaTools")
    limit_mb = rules.get("max_size_mb", 0) or 0
    if limit_mb > 0:
        if size_bytes is None:
            try:
                size_bytes = os.path.getsize(file_path)
            except OSError:
                size_bytes = None
        if size_bytes is not None and size_bytes > limit_mb * 1024 * 1024:
            return False, tr(
                "Skipped by rule: file is larger than {limit} MB.", "MediaTools",
            ).format(limit=limit_mb)
    return True, ""


def apply_verification_result(entry: dict, result: dict, checked_at: Optional[str] = None) -> dict:
    """Record one verification outcome on a history entry (in place) and
    append it to the entry's verification history. Returns the new record."""
    status = "passed" if result.get("ok") else ("failed" if result.get("available") else "unavailable")
    sha256 = result.get("sha256")
    previous = entry.get("file_sha256")
    record = {
        "checked_at": checked_at or time.strftime("%Y-%m-%d %H:%M"),
        "status": status,
        "sha256": sha256,
        "error": None if status == "passed" else result.get("error"),
        # True when the file's fingerprint differs from the last recorded one.
        "changed": bool(previous and sha256 and previous != sha256),
    }
    entry["verification_status"] = status
    entry["verification_error"] = record["error"]
    entry["verification_checked_at"] = record["checked_at"]
    if sha256:
        entry["file_sha256"] = sha256
    history = list(entry.get("verification_history") or [])
    history.append(record)
    entry["verification_history"] = history[-VERIFICATION_HISTORY_LIMIT:]
    return record


def seed_verification_history(entry: dict, checked_at: Optional[str] = None) -> None:
    """Give an entry that was verified (or skipped) at download time its
    first history record, so the history view and reports are never empty
    for it. Does nothing if it already has history or no recorded status."""
    status = entry.get("verification_status")
    if not status or entry.get("verification_history"):
        return
    entry["verification_checked_at"] = checked_at or entry.get("date") or time.strftime("%Y-%m-%d %H:%M")
    entry["verification_history"] = [{
        "checked_at": entry["verification_checked_at"], "status": status,
        "sha256": entry.get("file_sha256"), "error": entry.get("verification_error"),
        "changed": False,
    }]


def summarize_verification(entries: list) -> dict:
    counts = {"total": len(entries), "passed": 0, "failed": 0, "unavailable": 0, "skipped": 0, "not_recorded": 0}
    for entry in entries:
        status = entry.get("verification_status")
        counts[status if status in counts else "not_recorded"] += 1
    return counts


_VERIFICATION_REPORT_FIELDS = (
    "title", "file_path", "status", "sha256", "checked_at", "error", "checks", "hash_changed",
)


def _verification_report_row(entry: dict) -> dict:
    history = entry.get("verification_history") or []
    return {
        "title": entry.get("title", ""),
        "file_path": entry.get("file_path") or "",
        "status": entry.get("verification_status") or "not recorded",
        "sha256": entry.get("file_sha256") or "",
        "checked_at": entry.get("verification_checked_at") or "",
        "error": entry.get("verification_error") or "",
        "checks": len(history),
        "hash_changed": any(record.get("changed") for record in history),
    }


def export_verification_report(entries: list, destination: str) -> str:
    """Write verification results for history entries. The format follows
    the destination's extension: .json, .csv, or plain text otherwise."""
    rows = [_verification_report_row(entry) for entry in entries]
    summary = summarize_verification(entries)
    generated = time.strftime("%Y-%m-%d %H:%M:%S")
    extension = Path(destination).suffix.lower()
    if extension == ".json":
        with open(destination, "w", encoding="utf-8") as report_file:
            json.dump({"generated_at": generated, "summary": summary, "entries": rows}, report_file, indent=2)
    elif extension == ".csv":
        with open(destination, "w", encoding="utf-8", newline="") as report_file:
            writer = csv.DictWriter(report_file, fieldnames=_VERIFICATION_REPORT_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
    else:
        lines = [
            "Verification report", "===================", f"Generated: {generated}",
            "Files: {total} | Passed: {passed} | Failed: {failed} | Could not run: {unavailable} "
            "| Skipped: {skipped} | Not recorded: {not_recorded}".format(**summary), "",
        ]
        for row in rows:
            lines.append(f"{row['title']} [{row['status']}]")
            lines.append(f"  File: {row['file_path'] or 'unknown'}")
            if row["sha256"]:
                lines.append(f"  SHA-256: {row['sha256']}")
            if row["checked_at"]:
                lines.append(f"  Last checked: {row['checked_at']} ({row['checks']} check(s))")
            if row["hash_changed"]:
                lines.append("  WARNING: file contents changed between checks")
            if row["error"]:
                lines.append(f"  Error: {row['error']}")
            lines.append("")
        with open(destination, "w", encoding="utf-8") as report_file:
            report_file.write("\n".join(lines))
    return destination

def _suggest_keeper(group: dict) -> Optional[str]:
    """Best-effort "which one should I keep" suggestion for a duplicate
    group, or None when no confident choice can be made.

    Content groups (byte-identical): the files are identical, so any
    of them is *the same file*. The suggestion is the one whose path
    looks most canonical: shallowest (not buried under a backup
    tree), no copy-style markers in the filename ("copy", "(1)",
    "_backup"), and earliest mtime as the final tiebreaker (the
    original rather than a later copy).

    Filename groups (same name, different content): the files are
    *different* files. The largest is a rough proxy for the best
    quality - larger encoding at the same nominal resolution - so
    that one is suggested, but tagged "(suggested)" by the caller so
    the user understands it's advisory.

    The path/mtime heuristics are deliberately conservative. None of
    them guarantees the "right" answer, but all of them produce a
    plausible default so a user facing 10 identical files has a
    starting point."""
    files = group.get("files") or []
    if len(files) < 2:
        return None
    if group.get("kind") == "filename":
        # Same name, different content - larger is a quality proxy.
        def size_of(path):
            try:
                return os.path.getsize(path)
            except OSError:
                return 0
        return max(files, key=size_of)
    # Content group - byte-identical. Prefer the "original" copy.
    _COPY_MARKERS = ("copy", "(1)", "(2)", "(3)", "_1", "_2",
                     "_backup", "_backup_", "duplicate")
    def rank(path):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = float("inf")
        name_lower = Path(path).name.casefold()
        has_copy_marker = int(any(m in name_lower for m in _COPY_MARKERS))
        return (has_copy_marker, len(Path(path).parts), path.casefold(), mtime)
    return min(files, key=rank)

class DuplicateFilesDialog(QDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Duplicate File Finder", "MediaTools"))
        self.resize(700, 480)

        layout = QVBoxLayout(self)
        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText(tr("Choose a folder to scan...", "MediaTools"))
        folder_row.addWidget(self.folder_edit, 1)
        browse = QPushButton(tr("Browse...", "MediaTools"))
        browse.clicked.connect(self._browse_folder)
        folder_row.addWidget(browse)
        layout.addLayout(folder_row)

        self.recursive_check = QCheckBox(tr("Include subfolders", "MediaTools"))
        self.recursive_check.setChecked(True)
        layout.addWidget(self.recursive_check)
        self.scan_button = QPushButton(tr("Find duplicates", "MediaTools"))
        self.scan_button.setProperty("variant", "accent")
        self.scan_button.clicked.connect(self._scan)
        layout.addWidget(self.scan_button)
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText(tr("Duplicate groups will appear here. Nothing is deleted.", "MediaTools"))
        layout.addWidget(self.output, 1)
        self.finished.connect(self.deleteLater)

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Select folder to scan", "MediaTools"))
        if folder:
            self.folder_edit.setText(folder)

    def _scan(self) -> None:
        folder = self.folder_edit.text().strip()
        if not folder or not Path(folder).is_dir():
            QMessageBox.warning(self, tr("Folder required", "MediaTools"), tr("Choose an existing folder to scan.", "MediaTools"))
            return
        self.scan_button.setEnabled(False)
        self.output.setPlainText(tr("Scanning filenames and file contents...", "MediaTools"))
        run_in_background(
            find_duplicate_files, folder, self.recursive_check.isChecked(),
            on_done=self._show_results, on_error=self._scan_failed, pool=heavy_pool,
        )

    def _show_results(self, result: dict) -> None:
        self.scan_button.setEnabled(True)
        lines = []
        for group in result["groups"]:
            label = (
                tr("Same filename (not necessarily same content)", "MediaTools")
                if group["kind"] == "filename"
                else tr("Byte-identical content (SHA-256)", "MediaTools")
            )
            lines.append(f"{label}:")
            if group.get("sha256"):
                lines.append(f"  SHA-256: {group['sha256']}")
            lines.extend(f"  {path}" for path in group["files"])
            # 2.2: a "keep best quality" suggestion per group. Advisory
            # only - the dialog never deletes anything, so the label
            # makes clear this is a starting point, not an action.
            suggestion = _suggest_keeper(group)
            if suggestion:
                lines.append(
                    tr("  Suggested keeper: {path}", "MediaTools").format(
                        path=suggestion)
                )
            lines.append("")
        if result["unreadable"]:
            lines.append(tr("Could not read {count} file(s):", "MediaTools").format(count=len(result["unreadable"])))
            lines.extend(f"  {item['path']}: {item['error']}" for item in result["unreadable"])
        if not lines:
            lines.append(tr("No duplicates found.", "MediaTools"))
        self.output.setPlainText("\n".join(lines))

    def _scan_failed(self, message: str) -> None:
        self.scan_button.setEnabled(True)
        self.output.setPlainText(tr("Duplicate scan failed: {error}", "MediaTools").format(error=message))


class MetadataEditorDialog(QDialog):
    """Metadata tag editor.

    _FIELDS is built on demand rather than as a class attribute: the
    tr() calls inside it run at class-definition time otherwise, and
    this module can be imported before a QTranslator has been
    installed. The list is short and this is called at most once per
    dialog construction, so the recompute is free."""

    @classmethod
    def _fields(cls) -> tuple:
        return tuple(
            (field, tr(label, "MediaTools"), tag)
            for field, tag, label in METADATA_FIELDS
        )

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Metadata Editor", "MediaTools"))
        self.resize(720, 790)
        self.setMinimumSize(600, 560)

        layout = QVBoxLayout(self)
        source_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText(tr("Original media file", "MediaTools"))
        self.source_edit.textEdited.connect(self._clear_batch_selection)
        source_row.addWidget(self.source_edit, 1)
        source_browse = QPushButton(tr("Browse...", "MediaTools"))
        source_browse.clicked.connect(self._browse_source)
        source_row.addWidget(source_browse)
        batch_browse = QPushButton(tr("Add batch files...", "MediaTools"))
        batch_browse.clicked.connect(self._browse_batch_sources)
        source_row.addWidget(batch_browse)
        layout.addLayout(source_row)
        self._batch_sources = []
        self._source_tags = {}
        self.source_count_label = QLabel("")
        self.source_count_label.setProperty("role", "muted")
        layout.addWidget(self.source_count_label)
        self.source_edit.editingFinished.connect(self._source_path_edited)

        output_row = QHBoxLayout()
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText(tr("New file with edited metadata", "MediaTools"))
        output_row.addWidget(self.output_edit, 1)
        output_browse = QPushButton(tr("Save as...", "MediaTools"))
        output_browse.clicked.connect(self._browse_output)
        output_row.addWidget(output_browse)
        layout.addLayout(output_row)

        form_widget = QWidget()
        form = QGridLayout(form_widget)
        self.metadata_edits = {}
        for row, (key, label, _tag_name) in enumerate(self._fields()):
            form.addWidget(QLabel(label), row, 0)
            edit = QLineEdit()
            edit.textChanged.connect(self._refresh_metadata_preview)
            form.addWidget(edit, row, 1)
            self.metadata_edits[key] = edit
        metadata_scroll = QScrollArea()
        metadata_scroll.setWidgetResizable(True)
        metadata_scroll.setWidget(form_widget)
        metadata_scroll.setMinimumHeight(210)
        layout.addWidget(metadata_scroll, 1)

        self.preserve_metadata_check = QCheckBox(
            tr("Preserve metadata not listed above", "MediaTools")
        )
        self.preserve_metadata_check.setChecked(True)
        self.preserve_metadata_check.toggled.connect(self._refresh_metadata_preview)
        layout.addWidget(self.preserve_metadata_check)

        preview_label = QLabel(tr("Metadata preview", "MediaTools"))
        preview_label.setProperty("role", "title")
        layout.addWidget(preview_label)
        self.metadata_preview = QTextEdit()
        self.metadata_preview.setReadOnly(True)
        self.metadata_preview.setMaximumHeight(125)
        layout.addWidget(self.metadata_preview)

        edit_actions = QHBoxLayout()
        self.clear_metadata_button = QPushButton(tr("Clear metadata", "MediaTools"))
        self.clear_metadata_button.clicked.connect(self._clear_metadata)
        edit_actions.addWidget(self.clear_metadata_button)
        self.copy_metadata_button = QPushButton(tr("Copy metadata from another file...", "MediaTools"))
        self.copy_metadata_button.clicked.connect(self._copy_metadata_from_file)
        edit_actions.addWidget(self.copy_metadata_button)
        edit_actions.addStretch(1)
        layout.addLayout(edit_actions)

        self.template_hint = QLabel(tr(
            "Templates may use {stem}, {filename}, and {index}. Save/load templates to reuse tag sets.",
            "MediaTools",
        ))
        self.template_hint.setWordWrap(True)
        self.template_hint.setProperty("role", "muted")
        layout.addWidget(self.template_hint)
        template_row = QHBoxLayout()
        save_template = QPushButton(tr("Save template...", "MediaTools"))
        save_template.clicked.connect(self._save_template)
        load_template = QPushButton(tr("Load template...", "MediaTools"))
        load_template.clicked.connect(self._load_template)
        template_row.addWidget(save_template)
        template_row.addWidget(load_template)
        template_row.addStretch(1)
        layout.addLayout(template_row)
        self.replace_batch_check = QCheckBox(tr("Replace existing output copies (batch only)", "MediaTools"))
        layout.addWidget(self.replace_batch_check)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        layout.addWidget(self.status_label)
        self.save_button = QPushButton(tr("Write metadata copy", "MediaTools"))
        self.save_button.setProperty("variant", "accent")
        self.save_button.clicked.connect(self._save_copy)
        layout.addWidget(self.save_button, 0)
        self.finished.connect(self.deleteLater)

    def _browse_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Select media file", "MediaTools"))
        if path:
            self._batch_sources = []
            self.source_edit.setText(path)
            source = Path(path)
            self.output_edit.setText(str(source.with_name(f"{source.stem}_metadata{source.suffix}")))
            self.source_count_label.setText("")
            self._load_source_metadata(path)

    def _clear_batch_selection(self, _text: str) -> None:
        self._batch_sources = []
        self.source_count_label.clear()

    def _source_path_edited(self) -> None:
        self._clear_batch_selection(self.source_edit.text())
        path = self.source_edit.text().strip()
        if path and Path(path).is_file():
            self._load_source_metadata(path)
        else:
            self._source_tags = {}
            self._refresh_metadata_preview()

    def _load_source_metadata(self, path: str) -> None:
        self._source_tags = {}
        self.metadata_preview.setPlainText(tr("Reading source metadata...", "MediaTools"))
        run_in_background(
            probe_media_file, path,
            on_done=lambda data, source=path: self._source_metadata_loaded(source, data),
            on_error=lambda message, source=path: self._source_metadata_failed(source, message),
            pool=heavy_pool,
        )

    def _source_metadata_loaded(self, path: str, data: dict) -> None:
        if os.path.abspath(self.source_edit.text().strip()) != os.path.abspath(path):
            return
        self._source_tags = extract_standard_metadata(data)
        self._refresh_metadata_preview()

    def _source_metadata_failed(self, path: str, message: str) -> None:
        if os.path.abspath(self.source_edit.text().strip()) == os.path.abspath(path):
            self.metadata_preview.setPlainText(
                tr("Could not read source metadata: {error}", "MediaTools").format(error=message)
            )

    def _refresh_metadata_preview(self, *_args) -> None:
        preserved = dict(self._source_tags) if self.preserve_metadata_check.isChecked() else {}
        values = {
            field: edit.text().strip()
            for field, edit in self.metadata_edits.items()
        }
        merged = {**preserved, **{key: value for key, value in values.items() if value}}
        # L13c: iterate _fields() (which translates label at call time)
        # rather than METADATA_FIELDS directly. The raw tuple holds
        # English labels frozen at import; the preview would show them
        # even when every other label in the dialog is translated.
        lines = [
            f"{translated_label}: {merged[field]}"
            for field, translated_label, _tag_name in self._fields()
            if merged.get(field)
        ]
        if not self.preserve_metadata_check.isChecked():
            lines.insert(0, tr("Other source metadata will be removed.", "MediaTools"))
        elif self.source_edit.text().strip() and not self._source_tags:
            lines.insert(0, tr("Unlisted source tags will be preserved when available.", "MediaTools"))
        if not lines:
            lines.append(tr("No metadata values to write.", "MediaTools"))
        self.metadata_preview.setPlainText("\n".join(lines))

    def _clear_metadata(self) -> None:
        for edit in self.metadata_edits.values():
            edit.clear()
        self.preserve_metadata_check.setChecked(False)
        self.status_label.setText(
            tr("Existing metadata will be removed from the output copy.", "MediaTools")
        )

    def _copy_metadata_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Copy metadata from file", "MediaTools"),
            self.source_edit.text().strip(),
        )
        if not path:
            return
        self.copy_metadata_button.setEnabled(False)
        self.status_label.setText(tr("Reading metadata to copy...", "MediaTools"))

        def loaded(data: dict) -> None:
            self.copy_metadata_button.setEnabled(True)
            values = extract_standard_metadata(data)
            for field, value in values.items():
                self.metadata_edits[field].setText(value)
            self.status_label.setText(
                tr("Metadata copied into the editor fields.", "MediaTools")
            )

        def failed(message: str) -> None:
            self.copy_metadata_button.setEnabled(True)
            self.status_label.setText(
                tr("Could not copy metadata: {error}", "MediaTools").format(error=message)
            )

        run_in_background(probe_media_file, path, on_done=loaded, on_error=failed, pool=heavy_pool)

    def _browse_batch_sources(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Select media files", "MediaTools"))
        if paths:
            self._batch_sources = list(dict.fromkeys(os.path.abspath(path) for path in paths))
            self.source_edit.setText(self._batch_sources[0])
            self.output_edit.setText(str(Path(self._batch_sources[0]).parent))
            self.source_count_label.setText(
                tr("{count} source file(s) selected; output copies go to the folder above.", "MediaTools")
                .format(count=len(self._batch_sources))
            )
            self._load_source_metadata(self._batch_sources[0])

    def _browse_output(self) -> None:
        if self._batch_sources:
            path = QFileDialog.getExistingDirectory(self, tr("Select output folder", "MediaTools"), self.output_edit.text())
        else:
            path, _ = QFileDialog.getSaveFileName(self, tr("Save metadata copy", "MediaTools"), self.output_edit.text())
        if path:
            self.output_edit.setText(path)

    def _save_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Save metadata template", "MediaTools"), "", tr("JSON files (*.json)", "MediaTools"))
        if not path:
            return
        data = {key: edit.text() for key, edit in self.metadata_edits.items()}
        try:
            with open(path, "w", encoding="utf-8") as template_file:
                json.dump(data, template_file, indent=2, ensure_ascii=False)
        except OSError as error:
            QMessageBox.critical(self, tr("Save template", "MediaTools"), str(error))

    def _load_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Load metadata template", "MediaTools"), "", tr("JSON files (*.json)", "MediaTools"))
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as template_file:
                data = json.load(template_file)
            if not isinstance(data, dict):
                raise ValueError(tr("Template must contain a JSON object.", "MediaTools"))
            # The legacy_fields migration and the fill loop have to run
            # on the *success* path. They used to be indented under the
            # `if not isinstance(data, dict):` above - i.e. after the
            # raise - so they were unreachable and "Load template"
            # silently did nothing (H13). Dedented below.
            legacy_fields = {
                "date": "year",
                "track": "track_number",
                "disc": "disc_number",
            }
            for key, value in data.items():
                field = legacy_fields.get(key, key)
                if field in self.metadata_edits and isinstance(value, str):
                    self.metadata_edits[field].setText(value)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            QMessageBox.critical(self, tr("Load template", "MediaTools"), str(error))

    def _save_copy(self) -> None:
        sources = self._batch_sources or ([self.source_edit.text().strip()] if self.source_edit.text().strip() else [])
        sources = [path for path in sources if Path(path).is_file()]
        destination = self.output_edit.text().strip()
        batch = bool(self._batch_sources)
        if not sources or not destination:
            QMessageBox.warning(self, tr("Choose input and output", "MediaTools"), tr("Choose an existing source and a new output file or folder.", "MediaTools"))
            return
        if batch:
            if not Path(destination).is_dir():
                QMessageBox.warning(self, tr("Choose output folder", "MediaTools"), tr("Choose an existing output folder for batch editing.", "MediaTools"))
                return
            replace_existing = self.replace_batch_check.isChecked()
            if replace_existing:
                reply = QMessageBox.question(
                    self, tr("Replace output files", "MediaTools"),
                    tr("Replace existing metadata copies in the selected output folder?", "MediaTools"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
        else:
            source = sources[0]
            if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
                QMessageBox.warning(self, tr("Preserve the original", "MediaTools"), tr("Choose a different output file to preserve the original.", "MediaTools"))
                return
            replace_existing = False
            if Path(destination).exists():
                reply = QMessageBox.question(
                    self, tr("Replace output file", "MediaTools"),
                    tr("The output file already exists. Replace it?", "MediaTools"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
                replace_existing = True
        metadata = {
            tag_name: self.metadata_edits[field].text()
            for field, _label, tag_name in self._fields()
        }
        preserve_metadata = self.preserve_metadata_check.isChecked()
        if preserve_metadata and not any(value.strip() for value in metadata.values()):
            QMessageBox.information(self, tr("No metadata changes", "MediaTools"), tr("Enter at least one metadata value.", "MediaTools"))
            return
        self.status_label.setText(tr("Writing metadata copy/copies...", "MediaTools"))
        self.save_button.setEnabled(False)
        if batch:
            run_in_background(
                write_metadata_copies, sources, destination, metadata, replace_existing,
                preserve_metadata,
                on_done=self._save_batch_complete,
                on_error=self._save_failed,
                pool=heavy_pool,
            )
        else:
            # render_metadata_template is total: it never raises on
            # user text (see its docstring). The old code wrapped this
            # in `except ValueError`, which caught the "Invalid
            # metadata template" case but not the AttributeError /
            # IndexError that "{stem.x}" and "{0}" produced - those
            # propagated out of here and killed the write with a raw
            # traceback. With the regex-based renderer there's nothing
            # to catch, so the try/except is gone rather than left in
            # place as misleading "defensive" code.
            values = render_metadata_template(metadata, sources[0])
            run_in_background(
                write_metadata_copy, sources[0], destination, values, replace_existing,
                preserve_metadata,
                on_done=self._save_complete,
                on_error=self._save_failed,
                pool=heavy_pool,
            )

    def _save_complete(self, path: str) -> None:
        self.save_button.setEnabled(True)
        self.status_label.setText(tr("Metadata copy written: {path}", "MediaTools").format(path=path))

    def _save_batch_complete(self, results: list) -> None:
        self.save_button.setEnabled(True)
        counts = {status: sum(item["status"] == status for item in results) for status in ("written", "skipped", "failed")}
        lines = [
            tr("Batch complete: {written} written, {skipped} skipped, {failed} failed.", "MediaTools")
            .format(**counts)
        ]
        lines.extend(
            f"{item['status'].title()}: {item['source']} -> {item['path']}"
            + (f" ({item['error']})" if item.get("error") else "")
            for item in results
        )
        self.status_label.setText("\n".join(lines))

    def _save_failed(self, message: str) -> None:
        self.save_button.setEnabled(True)
        self.status_label.setText(tr("Metadata write failed: {error}", "MediaTools").format(error=message))