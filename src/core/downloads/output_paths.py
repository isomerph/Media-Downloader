"""Collision-free output paths for batch processing (audio and video dialogs) (split out of queue_manager.py)."""

from __future__ import annotations

from collections.abc import MutableSet
from pathlib import Path

# ============================================================================
# output_paths - Collision-free output paths for batch processing (audio and video dialogs).
# ============================================================================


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
