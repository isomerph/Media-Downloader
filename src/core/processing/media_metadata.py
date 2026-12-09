"""media_metadata.

Split out of core/processing/media.py; everything here is still importable from core.processing.media."""

import os
import re
import subprocess
from pathlib import Path

from core.base import tr
from core.utils import _subprocess_creation_flags, find_ffmpeg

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
    normalized = {str(key).casefold().replace("-", "_"): str(value) for key, value in (fmt.get("tags") or {}).items()}
    streams = data.get("streams") or []
    streams = sorted(streams, key=lambda stream: stream.get("codec_type") != "audio")
    for stream in streams:
        for key, value in (stream.get("tags") or {}).items():
            normalized.setdefault(str(key).casefold().replace("-", "_"), str(value))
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
    for key_name, _tag_name, _label in METADATA_FIELDS:
        value = next((normalized[key] for key in aliases[key_name] if normalized.get(key)), "")
        result[key_name] = value
    return result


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
            lambda match: values[match.group(1)],
            str(value),
        )

    return {key: substitute(value) for key, value in metadata.items()}


def write_metadata_copy(
    source: str, destination: str, metadata: dict, replace_existing: bool = False, preserve_metadata: bool = True
) -> str:
    executable = find_ffmpeg()
    if not executable:
        raise RuntimeError(tr("FFmpeg was not found. Check the bundled tools or install FFmpeg.", "MediaTools"))
    if not Path(source).is_file():
        raise ValueError(tr("Choose an existing source file.", "MediaTools"))
    if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
        raise ValueError(tr("Choose a different output file to preserve the original.", "MediaTools"))
    metadata_map = "0" if preserve_metadata else "-1"
    command = [
        executable,
        "-hide_banner",
        "-y" if replace_existing else "-n",
        "-i",
        source,
        "-map",
        "0",
        "-map_metadata",
        metadata_map,
        "-map_chapters",
        metadata_map,
        "-c",
        "copy",
    ]
    command.extend(
        arg for key, value in metadata.items() if value.strip() for arg in ("-metadata", f"{key}={value.strip()}")
    )
    command.append(destination)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        **_subprocess_creation_flags(),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-3000:] or tr("FFmpeg could not write the output file.", "MediaTools"))
    return destination


def write_metadata_copies(
    sources: list, output_folder: str, metadata: dict, replace_existing: bool = False, preserve_metadata: bool = True
) -> list:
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
                str(source_path),
                str(candidate),
                values,
                replace_existing=replace_existing,
                preserve_metadata=preserve_metadata,
            )
            results.append({"source": str(source_path), "status": "written", "path": str(candidate)})
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:  # incl. TimeoutExpired
            results.append(
                {"source": str(source_path), "status": "failed", "path": str(candidate), "error": str(error)}
            )
    return results
