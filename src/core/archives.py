"""Archive handling for the "extract" after-download rule (Qt-free).

* multi-part sets: ``name.part1.rar``, ``name.rar`` + ``name.r00``, ``name.7z.001``, ``name.zip.001``,
  ``name.zip`` + ``name.z01`` - extraction starts from the first volume and only when the set is complete;
* formats: zip and tar with the standard library, 7z with ``py7zr`` when installed, and everything else
  (RAR, multi-part, 7z) with 7-Zip (``7z``/``7zz``/``7za``) or ``unrar`` when one is found;
* passwords: a list tried in order (empty password first);
* every extracted path is checked to stay inside the target folder.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

MAX_PASSWORDS = 20

_PART_RAR = re.compile(r"^(?P<base>.+)\.part(?P<n>\d+)\.rar$", re.I)
_NUMBERED = re.compile(r"^(?P<base>.+\.(?:7z|zip|rar|tar|gz|bz2|xz))\.(?P<n>\d{3})$", re.I)
_OLD_RAR = re.compile(r"^(?P<base>.+)\.r(?P<n>\d{2})$", re.I)
_OLD_ZIP = re.compile(r"^(?P<base>.+)\.z(?P<n>\d{2})$", re.I)

ARCHIVE_SUFFIXES = (".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".tbz2", ".txz", ".7z", ".rar", ".001", ".z01")


class ArchiveError(Exception):
    """A readable reason an archive could not be extracted."""


class NeedPassword(ArchiveError):
    pass


class MissingParts(ArchiveError):
    pass


@dataclass
class ArchiveSet:
    first: Path                       # the file to open
    volumes: List[Path] = field(default_factory=list)   # every file that belongs to the set (including first)
    multipart: bool = False
    complete: bool = True
    missing: str = ""                 # what is missing, for the message


def _siblings(folder: Path) -> List[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return []


def _consecutive(numbers: List[int], start: int) -> Optional[int]:
    """The first missing number counting up from ``start``, or None if the run has no gap."""
    have = set(numbers)
    top = max(numbers) if numbers else start
    for n in range(start, top + 1):
        if n not in have:
            return n
    return None


def archive_set(path) -> ArchiveSet:
    """Find the volumes that belong with ``path`` and say whether the set is complete."""
    path = Path(path)
    name = path.name
    folder = path.parent

    m = _PART_RAR.match(name)
    if m:
        base = m.group("base").lower()
        width = len(m.group("n"))
        found = {}
        for p in _siblings(folder):
            pm = _PART_RAR.match(p.name)
            if pm and pm.group("base").lower() == base and len(pm.group("n")) == width:
                found[int(pm.group("n"))] = p
        gap = _consecutive(list(found), 1)
        first = found.get(1)
        if first is None or gap is not None:
            return ArchiveSet(first or path, [found[k] for k in sorted(found)], True, False,
                              f"part {gap or 1}")
        return ArchiveSet(first, [found[k] for k in sorted(found)], True, True)

    for rx, ext_first in ((_NUMBERED, None),):
        m = rx.match(name)
        if m:
            base = m.group("base").lower()
            found = {}
            for p in _siblings(folder):
                pm = rx.match(p.name)
                if pm and pm.group("base").lower() == base:
                    found[int(pm.group("n"))] = p
            gap = _consecutive(list(found), 1)
            if 1 not in found or gap is not None:
                return ArchiveSet(found.get(1, path), [found[k] for k in sorted(found)], True, False,
                                  f"part {gap or 1}")
            return ArchiveSet(found[1], [found[k] for k in sorted(found)], True, True)

    for rx, ext in ((_OLD_RAR, ".rar"), (_OLD_ZIP, ".zip")):
        m = rx.match(name)
        if m or name.lower().endswith(ext):
            base = (m.group("base") if m else path.stem).lower()
            head = None
            found = {}
            for p in _siblings(folder):
                if p.name.lower() == base + ext or (p.stem.lower() == base and p.suffix.lower() == ext):
                    head = p
                    continue
                pm = rx.match(p.name)
                if pm and pm.group("base").lower() == base:
                    found[int(pm.group("n"))] = p
            if not found:
                break                                   # a plain single archive
            if head is None:
                return ArchiveSet(path, sorted(found.values()), True, False, f"the {ext} file")
            # .z01 is the first split of a zip; .r00 the first after the .rar head
            gap = _consecutive(list(found), 0 if ext == ".rar" else 1)
            if gap is not None:
                return ArchiveSet(head, [head] + [found[k] for k in sorted(found)], True, False, f"part {gap}")
            return ArchiveSet(head, [head] + [found[k] for k in sorted(found)], True, True)

    return ArchiveSet(path, [path], False, True)


def archive_stem(path: Path) -> str:
    """Folder name to extract into: the archive name without any part or archive suffix."""
    name = path.name
    for rx in (_PART_RAR, _NUMBERED):
        m = rx.match(name)
        if m:
            name = m.group("base")
            break
    lower = name.lower()
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz"):
        if lower.endswith(suffix):
            return name[: -len(suffix)] or "archive"
    stem = Path(name).stem
    return stem or "archive"


def find_seven_zip() -> Optional[str]:
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return found
    if os.name == "nt":
        for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            base = os.environ.get(env)
            if base:
                exe = Path(base) / "7-Zip" / "7z.exe"
                if exe.is_file():
                    return str(exe)
    return None


def find_unrar() -> Optional[str]:
    found = shutil.which("unrar") or shutil.which("UnRAR")
    if found:
        return found
    if os.name == "nt":
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env)
            if base:
                exe = Path(base) / "WinRAR" / "UnRAR.exe"
                if exe.is_file():
                    return str(exe)
    return None


def clean_passwords(raw) -> List[str]:
    """Passwords from a text box (one per line) or a list, trimmed, de-duplicated, at most MAX_PASSWORDS."""
    items = raw.splitlines() if isinstance(raw, str) else list(raw or [])
    out: List[str] = []
    for item in items:
        item = str(item).strip()[:200]
        if item and item not in out:
            out.append(item)
        if len(out) >= MAX_PASSWORDS:
            break
    return out


def _is_zip_or_tar(path: Path) -> str:
    import tarfile
    import zipfile
    try:
        if zipfile.is_zipfile(path):
            return "zip"
        if tarfile.is_tarfile(path):
            return "tar"
    except OSError:
        pass
    return ""


def _check_tree(target: Path) -> int:
    """Count files; delete links and anything that resolves outside ``target`` (a hostile archive)."""
    root = target.resolve()
    count = 0
    for p in sorted(target.rglob("*"), key=lambda q: len(q.parts), reverse=True):
        try:
            if p.is_symlink() or not p.resolve().is_relative_to(root):
                p.unlink()
                continue
        except OSError:
            continue
        if p.is_file():
            count += 1
    return count


def _extract_zip(path: Path, target: Path, password: str) -> int:
    import zipfile
    root = target.resolve()
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if not (root / info.filename).resolve().is_relative_to(root):
                raise ArchiveError(f"Unsafe path in archive: {info.filename}")
        encrypted = any(i.flag_bits & 0x1 for i in zf.infolist())
        if encrypted and not password:
            raise NeedPassword("The archive needs a password.")
        try:
            zf.extractall(target, pwd=password.encode("utf-8") if password else None)
        except RuntimeError as error:
            if "password" in str(error).lower():
                raise NeedPassword("The password is wrong.") from error
            raise ArchiveError(str(error)) from error
        except zipfile.BadZipFile as error:
            raise ArchiveError(str(error)) from error
        return sum(1 for i in zf.infolist() if not i.is_dir())


def _extract_tar(path: Path, target: Path) -> int:
    from core.media import _safe_extract
    return _safe_extract(path, target)


def _extract_py7zr(path: Path, target: Path, password: str) -> int:
    import py7zr
    try:
        with py7zr.SevenZipFile(path, mode="r", password=password or None) as archive:
            if archive.needs_password() and not password:
                raise NeedPassword("The archive needs a password.")
            archive.extractall(path=target)
    except py7zr.exceptions.PasswordRequired as error:
        raise NeedPassword("The archive needs a password.") from error
    except py7zr.exceptions.Bad7zFile as error:
        raise ArchiveError(str(error)) from error
    except (py7zr.exceptions.UnsupportedCompressionMethodError, py7zr.exceptions.ArchiveError) as error:
        text = str(error)
        if "password" in text.lower() or "decrypt" in text.lower() or "crc" in text.lower():
            raise NeedPassword("The password is wrong.") from error
        raise ArchiveError(text) from error
    except NeedPassword:
        raise
    except Exception as error:  # noqa: BLE001 - a wrong password usually surfaces as an lzma/zlib/CRC error
        if password:
            raise NeedPassword("The password is wrong.") from error
        raise ArchiveError(f"Could not read the 7z archive: {error}") from error
    return _check_tree(target)


def _run_tool(args: List[str], abort_event: Optional[object], timeout: float = 3600.0) -> tuple:
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                text=True, errors="replace")
    except OSError as error:
        raise ArchiveError(f"Could not start the extractor: {error}") from error
    deadline = time.monotonic() + timeout
    while True:
        try:
            out, _ = proc.communicate(timeout=0.5)
            return proc.returncode, out or ""
        except subprocess.TimeoutExpired:
            if abort_event is not None and abort_event.is_set():
                proc.kill()
                proc.communicate()
                raise ArchiveError("Canceled.")
            if time.monotonic() > deadline:
                proc.kill()
                proc.communicate()
                raise ArchiveError("The extractor ran too long.")


def _classify_tool_failure(out: str) -> ArchiveError:
    low = out.lower()
    if any(w in low for w in ("wrong password", "enter password", "incorrect password", "encrypted file",
                              "cannot open encrypted", "checksum error in the encrypted", "password is incorrect")):
        return NeedPassword("The archive needs a password, or the password is wrong.")
    if any(w in low for w in ("unexpected end of archive", "missing volume", "next volume", "cannot find volume")):
        return MissingParts("Some parts of the archive are missing.")
    tail = [line for line in out.strip().splitlines() if line.strip()][-1:] or ["unknown error"]
    return ArchiveError(f"The extractor failed: {tail[0].strip()[:200]}")


def _extract_tool(first: Path, target: Path, password: str, abort_event, seven: Optional[str],
                  unrar: Optional[str]) -> int:
    if seven:
        args = [seven, "x", "-y", "-bd", f"-o{target}", f"-p{password}" if password else "-p-", "--", str(first)]
        # -p- is not accepted everywhere; an empty -p would prompt, so only pass it with a password
        if not password:
            args = [seven, "x", "-y", "-bd", f"-o{target}", "--", str(first)]
    elif unrar and first.suffix.lower() == ".rar":
        args = [unrar, "x", "-y", "-idq", f"-p{password}" if password else "-p-", str(first), str(target) + os.sep]
    else:
        raise ArchiveError("No extractor is installed. Install 7-Zip (7-zip.org) to extract RAR and multi-part "
                           "archives.")
    code, out = _run_tool(args, abort_event)
    if code != 0:
        raise _classify_tool_failure(out)
    return _check_tree(target)


def extract_set(path, target: Path, passwords=(), abort_event=None) -> int:
    """Extract the set that ``path`` belongs to into ``target`` (an empty, existing folder).
    Returns the file count. Raises MissingParts, NeedPassword or ArchiveError."""
    aset = archive_set(path)
    if not aset.complete:
        raise MissingParts(f"Waiting for {aset.missing}.")
    first = aset.first
    tries = [""] + clean_passwords(passwords)
    seven = find_seven_zip()
    unrar = find_unrar()
    kind = "" if aset.multipart else _is_zip_or_tar(first)
    suffix = first.suffix.lower()
    last: Optional[ArchiveError] = None
    for password in tries:
        if abort_event is not None and abort_event.is_set():
            raise ArchiveError("Canceled.")
        _clear(target)
        try:
            if kind == "zip":
                return _extract_zip(first, target, password)
            if kind == "tar":
                return _extract_tar(first, target)
            if suffix == ".7z" and not aset.multipart and not seven:
                try:
                    import importlib.util
                    if importlib.util.find_spec("py7zr") is None:
                        raise ImportError
                except ImportError:
                    raise ArchiveError("No extractor is installed. Install 7-Zip (7-zip.org) to extract 7z "
                                       "and RAR archives.") from None
                return _extract_py7zr(first, target, password)
            return _extract_tool(first, target, password, abort_event, seven, unrar)
        except NeedPassword as error:
            last = error
            continue
    raise last or ArchiveError("Could not extract.")


def _clear(target: Path) -> None:
    for child in list(target.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


def delete_set(path) -> int:
    """Delete every volume of the set; returns how many files were removed."""
    removed = 0
    for volume in archive_set(path).volumes:
        try:
            volume.unlink()
            removed += 1
        except OSError:
            pass
    return removed
