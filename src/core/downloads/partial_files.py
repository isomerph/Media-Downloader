"""Orphaned and leftover download files: finding, deleting and clearing partials (split out of QueueManager)."""

from __future__ import annotations

import glob
import re
import shutil
import time
from pathlib import Path

import yt_dlp

from core.downloads.queue_item import QueueItem
from core.utils import sanitize_filename

SIDECAR_SUFFIXES = (".info.json", ".description", ".annotations.xml")


def find_orphaned_sidecars(folder: Path, min_age_days: float = 0) -> list[Path]:
    """Metadata files yt-dlp writes next to a video (``.info.json``, ``.description``, ``.annotations.xml``) whose
    video is gone. A file counts only when no other file in the folder shares its name up to the extension, so a
    sidecar of a finished or in-progress download (its ``.part`` file shares the name) is never listed. Any other
    file with the same name (a picture, subtitles) also keeps it, to be safe. Not recursive."""
    folder = Path(folder)
    try:
        entries = [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return []
    names = [p.name for p in entries]
    found: list[Path] = []
    for path in entries:
        suffix = next((s for s in SIDECAR_SUFFIXES if path.name.lower().endswith(s)), None)
        if suffix is None:
            continue
        stem = path.name[: -len(suffix)]
        prefix = stem + "."
        if any(n != path.name and n.startswith(prefix) and not n.lower().endswith(SIDECAR_SUFFIXES) for n in names):
            continue
        if min_age_days > 0:
            try:
                if time.time() - path.stat().st_mtime < min_age_days * 86400:
                    continue
            except OSError:
                continue
        found.append(path.resolve())
    return sorted(found)


class PartialFiles:
    """Orphaned and leftover download files: finding, deleting and clearing partials (split out of QueueManager)."""

    def __init__(self, manager):
        self._m = manager

    def cleanup_partial_files(self, item_id: str) -> None:
        """Public entry point for the queue-widget's "Clean Up Partial
        Files" action. Safe to call on any item; the underlying helper
        is a no-op when there's no anchor to work from."""
        item = self._m.queue_items.get(item_id)
        if item is None:
            return
        self._clear_partial_download_files(item)

    def find_orphaned_partials(self, folder: str, min_age_days: float = 0, include_sidecars: bool = False) -> list:
        """Item 12: find .part / .ytdl / .aria2 files in `folder` that
        don't belong to any queue item.

        Ownership is determined the same way
        _clear_partial_download_files determines it, just in bulk:
        each item contributes its recorded file_path (with partial
        suffixes attached) and its title-anchored outtmpl matches.
        Any partial file on disk that no item claims is considered
        orphaned.

        Safety: if an item's outtmpl has no %(title)s anchor and no
        file_path is recorded, that item contributes nothing to the
        owned set - which means files that would have belonged to it
        are never flagged as orphaned. That's the right failure mode:
        leaving a stray .part behind is recoverable, but deleting a
        live download's partial is not.

        `min_age_days` keeps only files not modified for that long, so a partial from today's session is never
        offered while one abandoned weeks ago is.

        `include_sidecars` also lists leftover ``.info.json``, ``.description`` and ``.annotations.xml`` files whose
        video is gone (see ``find_orphaned_sidecars``); it is off unless asked for.

        Returns a sorted list of Path objects. Non-recursive: only
        scans the immediate folder, matching the safety scope of
        _clear_partial_download_files (which never touches anything
        outside the item's own folder either)."""
        folder_path = Path(folder).resolve()
        if not folder_path.is_dir():
            return []

        owned: set = set()

        for item in self._m.queue_items.values():
            # Path-based ownership: file_path + partial suffixes.
            fp = item.get("file_path")
            if fp:
                try:
                    fp_resolved = Path(fp).resolve()
                except OSError:
                    fp_resolved = None
                if fp_resolved is not None:
                    for suffix in (".part", ".ytdl", ".aria2"):
                        owned.add(str(fp_resolved) + suffix)
                    try:
                        for match in fp_resolved.parent.glob(
                            glob.escape(fp_resolved.name) + ".part-Frag*",
                        ):
                            try:
                                owned.add(str(match.resolve()))
                            except OSError:
                                pass
                    except (OSError, ValueError):
                        pass

            # A direct download writes "<name>.part" before it has any recorded file_path; while it is still
            # active, that file is not an orphan, whatever number was added to the name.
            if (item.get("options") or {}).get("_job_kind") == "direct" and item.get("status") not in (
                "Done",
                "Failed",
                "Canceled",
            ):
                name = str((item.get("options") or {}).get("direct_filename") or item.get("title") or "")
                stem = Path(name).stem
                where = Path(item.get("folder") or folder_path)
                if stem:
                    try:
                        for match in where.glob(glob.escape(stem) + "*.part"):
                            owned.add(str(match.resolve()))
                    except (OSError, ValueError):
                        pass
            # Outtmpl-based ownership: expand the pattern, match siblings.
            outtmpl = (item.get("options") or {}).get("outtmpl")
            if isinstance(outtmpl, dict):
                outtmpl = outtmpl.get("default")
            if not isinstance(outtmpl, str) or "%(title)s" not in outtmpl:
                continue
            try:
                safe_title = yt_dlp.utils.sanitize_filename(
                    item.get("title") or "untitled",
                    restricted=False,
                )
            except Exception:
                safe_title = sanitize_filename(item.get("title") or "untitled")

            wildcard = "__YTDLP_GLOB_WILDCARD__"
            pattern = outtmpl.replace("%(title)s", safe_title)
            pattern = re.sub(r"%\([^)]+\)(?:0?\d+)?[a-zA-Z]", wildcard, pattern)
            pattern = glob.escape(pattern).replace(wildcard, "*")

            pattern_path = Path(pattern)
            if pattern_path.is_absolute():
                search_root = pattern_path.parent
                base_pattern = pattern_path.name
            else:
                item_folder = item.get("folder")
                search_root = Path(item_folder) if item_folder else folder_path
                base_pattern = pattern_path.name

            # Refuse a pattern that's nothing but wildcards - the same
            # belt-and-braces guard _clear_partial_download_files uses.
            if not re.search(r"[A-Za-z0-9]", base_pattern):
                continue

            for suffix in (
                ".part",
                ".part.*",
                ".ytdl",
                ".aria2",
                ".part-Frag*",
                ".part-Frag*.ytdl",
            ):
                try:
                    for match in search_root.glob(base_pattern + suffix):
                        try:
                            owned.add(str(match.resolve()))
                        except OSError:
                            pass
                except (OSError, ValueError):
                    continue

        # Scan the target folder for partials.
        candidates: set = set()
        for suffix in ("*.part", "*.ytdl", "*.aria2", "*.part-Frag*"):
            try:
                candidates.update(folder_path.glob(suffix))
            except (OSError, ValueError):
                continue

        orphaned = []
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if not resolved.is_file():
                continue
            if str(resolved) in owned:
                continue
            if min_age_days > 0:
                try:
                    if time.time() - resolved.stat().st_mtime < min_age_days * 86400:
                        continue
                except OSError:
                    continue
            orphaned.append(resolved)
        if include_sidecars:
            orphaned.extend(p for p in find_orphaned_sidecars(folder_path, min_age_days) if p not in orphaned)
        return sorted(orphaned)

    def delete_orphaned_partials(
        self, paths: list, quarantine: str | Path | None = None, to_trash: bool = False
    ) -> tuple:
        """Item 12: delete the given orphaned partial files. Returns
        (deleted_count, error_messages). Errors are non-fatal - one
        locked file shouldn't stop the rest of the sweep.

        With `quarantine`, files are moved into that folder instead of deleted, so a wrong guess can be undone;
        a name that is already taken there gets a number added. With `to_trash` they go to the system's Recycle Bin /
        Trash instead; a file the system refuses to take is kept and reported (never deleted for good)."""
        deleted = 0
        errors: list = []
        if to_trash:
            from core.system.trash import move_to_trash

            for p in paths:
                try:
                    if p.is_file():
                        move_to_trash(p)
                        deleted += 1
                except OSError as e:
                    errors.append(f"{p}: {e}")
            return deleted, errors
        if quarantine is not None:
            try:
                Path(quarantine).mkdir(parents=True, exist_ok=True)
            except OSError as e:
                return 0, [f"{quarantine}: {e}"]
        for p in paths:
            try:
                if p.is_file():
                    if quarantine is None:
                        p.unlink()
                    else:
                        target = Path(quarantine) / p.name
                        n = 1
                        while target.exists():
                            target = Path(quarantine) / f"{p.name}.{n}"
                            n += 1
                        shutil.move(str(p), str(target))
                    deleted += 1
            except OSError as e:
                errors.append(f"{p}: {e}")
        return deleted, errors

    def _clear_partial_download_files(self, item: QueueItem) -> None:
        """Remove this item's leftover partial files from disk.

        Called before re-starting an item so a fresh download doesn't
        silently resume a corrupted .part that was left by the previous
        attempt. Getting this wrong is worse than doing nothing, so the
        function is deliberately conservative:

          * It prefers the item's own recorded output path
            (item["file_path"], set by _on_file_ready /
            _on_postprocessor) whenever it's present. That's the exact
            filename yt-dlp reported, so no template expansion or
            wildcard inference is needed to identify it.

          * It only falls back to expanding the output template when
            the template contains %(title)s. That field is what anchors
            the pattern to *this* item; without it, every other yt-dlp
            field in the template becomes a wildcard and the resulting
            pattern can match any file in the folder. The old
            implementation did exactly that and would happily delete
            every ".part" file in the directory when asked to restart
            an item whose template was, say, "%(id)s.%(ext)s".

          * Even with an anchor, it refuses to proceed if the derived
            pattern contains no literal alphanumeric character. A
            pattern like "*.*" or "*" is a signal that the anchor was
            lost somewhere upstream - deleting on it would be
            collateral damage with extra steps.

          * Every candidate is resolved and checked to lie inside the
            item's own folder (or the pattern's own parent, when the
            template was absolute) before being unlinked, and only
            regular files are removed. A template like
            "../../%(title)s.%(ext)s" therefore can't reach outside
            where it should.

        A skipped cleanup is logged but not treated as an error: a
        stale .part on disk is annoying, but deleting a stranger's
        partial download because we guessed at a filename is not
        recoverable."""
        options = item.get("options") or {}
        output_template = options.get("outtmpl")
        if isinstance(output_template, dict):
            output_template = output_template.get("default")

        # Prefer the exact path yt-dlp reported. When present this is
        # all we need, and it's the common case for anything that got
        # far enough along to have a file_path set.
        known_path = item.get("file_path")
        base_pattern: str | None = None
        folder_path: Path | None = None

        if isinstance(known_path, str) and known_path:
            known = Path(known_path)
            base_pattern = known.name
            folder_path = known.parent

        if base_pattern is None:
            if not isinstance(output_template, str) or "%(title)s" not in output_template:
                # No usable anchor: nothing tells us which files on
                # disk belong to this item. Leave them alone.
                self._m.log.emit(
                    "Not removing leftover partial files for "
                    f"{item.get('title', 'item')!r}: no recorded output path, "
                    "and its filename template has no %(title)s field to "
                    "anchor a safe pattern on."
                )
                return

            try:
                safe_title = yt_dlp.utils.sanitize_filename(
                    item.get("title") or "untitled",
                    restricted=False,
                )
            except Exception:
                safe_title = sanitize_filename(item.get("title") or "untitled")

            wildcard = "__YTDLP_GLOB_WILDCARD__"
            pattern = output_template.replace("%(title)s", safe_title)
            pattern = re.sub(r"%\([^)]+\)(?:0?\d+)?[a-zA-Z]", wildcard, pattern)
            pattern = glob.escape(pattern).replace(wildcard, "*")

            pattern_path = Path(pattern)
            base_pattern = pattern_path.name
            if pattern_path.is_absolute():
                folder_path = pattern_path.parent
            else:
                folder = item.get("folder")
                folder_path = Path(folder) if isinstance(folder, str) and folder else Path.cwd()

        # Refuse a pattern that's nothing but wildcards and punctuation.
        # This is the belt to the %(title)s brace above: if a future
        # edit lets an unanchored pattern through, this is the last
        # line of defence before it becomes a `*.*` delete.
        if not re.search(r"[A-Za-z0-9]", base_pattern or ""):
            self._m.log.emit(
                "Not removing leftover partial files for "
                f"{item.get('title', 'item')!r}: derived pattern "
                f"{base_pattern!r} has no literal characters and would "
                "match every file in the folder."
            )
            return

        if folder_path is None:
            # Shouldn't happen given the branches above, but keep the
            # contract honest rather than crashing.
            return

        partial_suffixes = (
            ".part",
            ".part.*",
            ".ytdl",
            ".aria2",
            ".part-Frag*",
            ".part-Frag*.ytdl",
        )
        roots = [base_pattern]
        # yt-dlp names partials "<final>.<ext>.part" and similar, so a
        # ".*"-suffixed template pattern also needs the bare form
        # ("<title>.part" without an extension) tried.
        if base_pattern.endswith(".*"):
            roots.append(base_pattern[:-2])

        candidates: set[Path] = set()
        for root in roots:
            for suffix in partial_suffixes:
                try:
                    candidates.update(folder_path.glob(root + suffix))
                except (OSError, ValueError):
                    continue

        try:
            scope_resolved = folder_path.resolve()
        except OSError:
            return

        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            # Scope guard: never touch anything that resolves outside
            # the item's own folder. Path.resolve() collapses symlinks,
            # so a candidate that points elsewhere is skipped rather
            # than followed. `resolved == scope_resolved` is rejected
            # too - we delete files, not the folder itself.
            if resolved == scope_resolved or scope_resolved not in resolved.parents:
                continue
            try:
                if resolved.is_file():
                    resolved.unlink()
            except OSError as error:
                self._m.log.emit(f"Could not remove partial file {resolved}: {error}")

    def delete_downloaded_file(self, item_id: str) -> bool:
        item = self._m.queue_items.get(item_id)
        if not item or item["status"] != "Done" or not item.get("file_path"):
            return False
        path = Path(item["file_path"])
        try:
            path.unlink()
        except OSError as error:
            self._m.log.emit(f"Could not delete {path}: {error}")
            return False
        item["file_path"] = None
        item["file_size_bytes"] = 0
        self._m.item_changed.emit(item_id)
        self._m.log.emit(f"Deleted downloaded file: {path}")
        return True

    def summarize(self, folder: str, min_age_days: float = 0, include_sidecars: bool = False) -> dict:
        """Item 12 / R14: summarize recoverable space from orphaned partials and completed downloads.

        Returns a dict with:
          - partial_count: number of orphaned partial files
          - partial_size_bytes: total size of orphaned partial files
          - partial_count_after_age: number after min_age_days filter
          - partial_size_after_age: size after min_age_days filter
          - completed_count: number of completed downloads with files in folder
          - completed_size_bytes: total size of completed downloads
          - oldest_completed_name: name of the oldest completed file
          - oldest_completed_age_days: age of the oldest completed file in days
          - sidecar_count: number of orphaned sidecar files (if include_sidecars)
          - sidecar_size_bytes: total size of orphaned sidecar files

        This is a read-only operation - no files are deleted.
        """
        import time

        folder_path = Path(folder).resolve()
        if not folder_path.is_dir():
            return {
                "partial_count": 0,
                "partial_size_bytes": 0,
                "partial_count_after_age": 0,
                "partial_size_after_age": 0,
                "completed_count": 0,
                "completed_size_bytes": 0,
                "oldest_completed_name": "",
                "oldest_completed_age_days": 0,
                "sidecar_count": 0,
                "sidecar_size_bytes": 0,
            }

        now = time.time()
        result = {
            "partial_count": 0,
            "partial_size_bytes": 0,
            "partial_count_after_age": 0,
            "partial_size_after_age": 0,
            "completed_count": 0,
            "completed_size_bytes": 0,
            "oldest_completed_name": "",
            "oldest_completed_age_days": 0.0,
            "sidecar_count": 0,
            "sidecar_size_bytes": 0,
        }
        # mypy type narrowing for dict values
        partial_count: int = 0
        partial_size_bytes: int = 0
        partial_count_after_age: int = 0
        partial_size_after_age: int = 0
        completed_count: int = 0
        completed_size_bytes: int = 0
        oldest_completed_name: str = ""
        oldest_completed_age_days: float = 0.0
        sidecar_count: int = 0
        sidecar_size_bytes: int = 0

        # Orphaned partials (with and without age filter)
        all_orphans = self.find_orphaned_partials(folder, 0, False)  # sidecars are counted separately below
        for p in all_orphans:
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            partial_count += 1
            partial_size_bytes += size

            # Age filter
            try:
                mtime = p.stat().st_mtime
                age_days = (now - mtime) / 86400
                if age_days >= min_age_days:
                    partial_count_after_age += 1
                    partial_size_after_age += size
            except OSError:
                pass

        # Sidecars (separate count for clarity)
        if include_sidecars:
            sidecars = find_orphaned_sidecars(folder_path, min_age_days)
            for p in sidecars:
                try:
                    size = p.stat().st_size
                except OSError:
                    size = 0
                sidecar_count += 1
                sidecar_size_bytes += size

        # Completed downloads with files in this folder
        rows = []
        for item in self._m.queue_items.values():
            if item.get("status") != "Done":
                continue
            file_path = item.get("file_path")
            if not file_path:
                continue
            try:
                path = Path(file_path).resolve()
                if folder_path not in path.parents and path != folder_path:
                    continue
                size = path.stat().st_size
                mtime = path.stat().st_mtime
                rows.append((mtime, path, size))
            except OSError:
                continue

        rows.sort(key=lambda r: r[0])  # oldest first
        completed_count = len(rows)
        completed_size_bytes = sum(r[2] for r in rows)
        if rows:
            oldest_mtime, oldest_path, _ = rows[0]
            oldest_completed_name = oldest_path.name
            oldest_completed_age_days = (now - oldest_mtime) / 86400

        result["partial_count"] = partial_count
        result["partial_size_bytes"] = partial_size_bytes
        result["partial_count_after_age"] = partial_count_after_age
        result["partial_size_after_age"] = partial_size_after_age
        result["completed_count"] = completed_count
        result["completed_size_bytes"] = completed_size_bytes
        result["oldest_completed_name"] = oldest_completed_name
        result["oldest_completed_age_days"] = oldest_completed_age_days
        result["sidecar_count"] = sidecar_count
        result["sidecar_size_bytes"] = sidecar_size_bytes

        return result
