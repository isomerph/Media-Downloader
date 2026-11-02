"""Collision-free output paths for batch processing (audio and video dialogs).

A name is unusable when it was already handed out earlier in the same batch
*or* when a file with that name already exists on disk. The second check is
what stops a re-run, or a folder that already holds ``song.mp3``, from being
silently overwritten by FFmpeg's ``-y``.
"""
from __future__ import annotations

from pathlib import Path
from typing import MutableSet


def unique_output_path(folder, source_name: str, used: MutableSet[str]) -> Path:
    """Return ``folder/source_name`` or the first ``stem_N.ext`` that is free.

    `used` is the set of lower-cased names already assigned in this batch; the
    chosen name is added to it."""
    name = Path(source_name)
    candidate = Path(folder) / name.name
    counter = 1
    while candidate.name.lower() in used or candidate.exists():
        candidate = Path(folder) / f"{name.stem}_{counter}{name.suffix}"
        counter += 1
    used.add(candidate.name.lower())
    return candidate