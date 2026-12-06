"""media_duplicates.

Split out of core/processing/media.py; everything here is still importable from core.processing.media."""

import hashlib
import os
import re
import stat as stat_module
import threading
from pathlib import Path
from typing import Optional
from core.base import tr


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
                from core.utils import CancelledError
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


def find_duplicate_files(folder: str, recursive: bool = True, abort_event=None) -> dict:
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
        if abort_event is not None and abort_event.is_set():
            return {"groups": [], "unreadable": [], "aborted": True}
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
        if abort_event is not None and abort_event.is_set():
            return {"groups": [], "unreadable": [], "aborted": True}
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
            if abort_event is not None and abort_event.is_set():
                return {"groups": [], "unreadable": [], "aborted": True}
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
                if abort_event is not None and abort_event.is_set():
                    return {"groups": [], "unreadable": [], "aborted": True}
                try:
                    fingerprint = sha256_file(path_str, abort_event=abort_event)
                except OSError as error:
                    unreadable.append({"path": path_str, "error": str(error)})
                    continue
                except Exception:
                    if abort_event is not None and abort_event.is_set():
                        return {"groups": [], "unreadable": [], "aborted": True}
                    raise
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
            if abort_event is not None and abort_event.is_set():
                return {"groups": [], "unreadable": [], "aborted": True}
            try:
                head_hash = sha256_head(path_str, _DUPLICATE_HEAD_BYTES)
            except OSError as error:
                unreadable.append({"path": path_str, "error": str(error)})
                continue
            by_head.setdefault(head_hash, []).append(path_str)

        for head_paths in by_head.values():
            if abort_event is not None and abort_event.is_set():
                return {"groups": [], "unreadable": [], "aborted": True}
            if len(head_paths) < 2:
                continue
            for path_str in head_paths:
                if abort_event is not None and abort_event.is_set():
                    return {"groups": [], "unreadable": [], "aborted": True}
                try:
                    fingerprint = sha256_file(path_str, abort_event=abort_event)
                except OSError as error:
                    unreadable.append({"path": path_str, "error": str(error)})
                    continue
                except Exception:
                    if abort_event is not None and abort_event.is_set():
                        return {"groups": [], "unreadable": [], "aborted": True}
                    raise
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

# BUG-52: whole-word markers, so "Copyright" or "Season_1" are not copies.
_COPY_MARKER_RE = re.compile(
    r"(?:(?<![a-z0-9])(?:copy|duplicate|backup)(?![a-z0-9])"
    r"|\(\d+\)\s*$)"
)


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
    def rank(path):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = float("inf")
        name_lower = Path(path).stem.casefold()
        has_copy_marker = int(bool(_COPY_MARKER_RE.search(name_lower)))
        # BUG-52: mtime now comes before the path text. The path is unique,
        # so as the last key it never decided anything.
        return (has_copy_marker, len(Path(path).parts), mtime, path.casefold())
    return min(files, key=rank)
