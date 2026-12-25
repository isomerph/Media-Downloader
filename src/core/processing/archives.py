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
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_PASSWORDS = 20
MAX_MEMBERS = 200_000  # files in one archive; more is a bomb or a mistake
DISK_MARGIN = 1 << 30  # leave 1 GiB free after extracting

_PART_RAR = re.compile(r"^(?P<base>.+)\.part(?P<n>\d+)\.rar$", re.I)
_NUMBERED = re.compile(r"^(?P<base>.+\.(?:7z|zip|rar|tar|gz|bz2|xz))\.(?P<n>\d{3})$", re.I)
_OLD_RAR = re.compile(r"^(?P<base>.+)\.(?P<l>[rs])(?P<n>\d{2})$", re.I)  # .r00 - .r99, then .s00 - .s99
_OLD_ZIP = re.compile(r"^(?P<base>.+)\.z(?P<n>\d{2})$", re.I)


class ArchiveError(Exception):
    """A readable reason an archive could not be extracted."""


class _UseTool(ArchiveError):
    """The standard library cannot read this zip (AES encryption, unusual compression); 7-Zip can."""


class NeedPassword(ArchiveError):
    pass


class MissingParts(ArchiveError):
    pass


@dataclass
class ArchiveSet:
    first: Path  # the file to open
    volumes: list[Path] = field(default_factory=list)  # every file that belongs to the set (including first)
    multipart: bool = False
    complete: bool = True
    missing: str = ""  # what is missing, for the message


def _siblings(folder: Path) -> list[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return []


def _volume_number(match) -> int:
    n = int(match.group("n"))
    letter = match.groupdict().get("l") or ""
    return n + 100 if letter.lower() == "s" else n  # after .r99 RAR continues with .s00


def _consecutive(numbers: list[int], start: int) -> int | None:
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
        found = {}
        for p in _siblings(folder):
            pm = _PART_RAR.match(p.name)
            if pm and pm.group("base").lower() == base:
                found[int(pm.group("n"))] = p
        gap = _consecutive(list(found), 1)
        first = found.get(1)
        if first is None or gap is not None:
            return ArchiveSet(first or path, [found[k] for k in sorted(found)], True, False, f"part {gap or 1}")
        return ArchiveSet(first, [found[k] for k in sorted(found)], True, True)

    for rx, _ext_first in ((_NUMBERED, None),):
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
                return ArchiveSet(
                    found.get(1, path), [found[k] for k in sorted(found)], True, False, f"part {gap or 1}"
                )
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
                    found[_volume_number(pm)] = p
            if not found:
                break  # a plain single archive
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


def find_seven_zip() -> str | None:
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


def find_unrar() -> str | None:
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


def clean_passwords(raw) -> list[str]:
    """Passwords from a text box (one per line) or a list, trimmed, de-duplicated, at most MAX_PASSWORDS."""
    items = raw.splitlines() if isinstance(raw, str) else list(raw or [])
    out: list[str] = []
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


def _drop_link(p: Path) -> None:
    try:
        p.unlink()
    except OSError:
        try:
            os.rmdir(p)  # a directory link on Windows
        except OSError:
            pass


def _check_tree(target: Path) -> int:
    """Count files and remove every link an archive created. Nothing is followed: a link is removed itself, and
    what it points at is never touched. A file that still resolves outside ``target`` is not counted."""
    root = target.resolve()
    count = 0
    for folder, dirs, files in os.walk(target, topdown=False, followlinks=False):
        for name in dirs + files:
            p = Path(folder) / name
            try:
                if p.is_symlink():
                    _drop_link(p)
                    continue
                if not p.resolve().is_relative_to(root):
                    continue
            except OSError:
                continue
            if name in files:
                count += 1
    return count


def _check_budget(target: Path, members: int, total_bytes: int) -> None:
    """Refuse an archive that claims more files than ``MAX_MEMBERS`` or more bytes than the folder has room for.
    Done from the archive's own listing, before anything is written, so a zip bomb never fills the disk."""
    if members > MAX_MEMBERS:
        raise ArchiveError(f"The archive holds {members:,} files, which is more than the {MAX_MEMBERS:,} allowed.")
    try:
        free = shutil.disk_usage(target).free
    except OSError:
        return
    if total_bytes > max(0, free - DISK_MARGIN):
        raise ArchiveError(
            f"The archive would unpack to {total_bytes / 1e9:.1f} GB but only {free / 1e9:.1f} GB is free here."
        )


def _unsafe_member(name: str, root: Path) -> bool:
    """True for an archive entry that is absolute, climbs out with '..', or names a drive."""
    if not name or name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
        return True
    return not (root / name).resolve().is_relative_to(root)


def _extract_zip(path: Path, target: Path, password: str) -> int:
    import zipfile

    root = target.resolve()
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if not (root / info.filename).resolve().is_relative_to(root):
                raise ArchiveError(f"Unsafe path in archive: {info.filename}")
        _check_budget(target, len(zf.infolist()), sum(i.file_size for i in zf.infolist()))
        if any(i.compress_type == 99 for i in zf.infolist()):  # 99 = WinZip AES
            raise _UseTool("This zip uses AES encryption.")
        encrypted = any(i.flag_bits & 0x1 for i in zf.infolist())
        if encrypted and not password:
            raise NeedPassword("The archive needs a password.")
        try:
            zf.extractall(target, pwd=password.encode("utf-8") if password else None)  # noqa: S202 (names checked before)
        except NotImplementedError as error:
            raise _UseTool(str(error)) from error
        except RuntimeError as error:
            if "password" in str(error).lower():
                raise NeedPassword("The password is wrong.") from error
            raise ArchiveError(str(error)) from error
        except (zipfile.BadZipFile, zlib.error, EOFError) as error:
            if password:  # a wrong password passes the one-byte check now and then and fails the CRC
                raise NeedPassword("The password is wrong.") from error
            raise ArchiveError(str(error)) from error
    return _check_tree(target)


def _extract_tar(path: Path, target: Path, abort_event: Any = None) -> int:
    """A tarball (plain, gz, bz2 or xz). Names are checked, links and devices refused, the member count and the
    declared size are held to the same budget as every other format, and the loop stops when the user cancels."""
    import lzma
    import tarfile

    root = target.resolve()
    try:
        with tarfile.open(path) as tf:
            members: list[tarfile.TarInfo] = []
            total = 0
            for member in tf:  # counted as it is read: a flood of entries stops early
                if len(members) >= MAX_MEMBERS:
                    raise ArchiveError(f"The archive holds more than the {MAX_MEMBERS:,} files allowed.")
                if _unsafe_member(member.name, root) or member.issym() or member.islnk() or member.isdev():
                    raise ArchiveError(f"Unsafe entry in archive: {member.name}")
                members.append(member)
                total += member.size if member.isfile() else 0
            _check_budget(target, len(members), total)
            for member in members:
                if abort_event is not None and abort_event.is_set():
                    raise ArchiveError("Canceled.")
                tf.extract(member, target, filter="data")
    except (tarfile.TarError, OSError, EOFError, lzma.LZMAError, zlib.error) as error:
        raise ArchiveError(f"Could not read the archive: {error}") from error
    return _check_tree(target)


def _extract_single(path: Path, target: Path, abort_event: Any = None) -> int:
    """A lone .gz / .bz2 / .xz file (not a tarball): decompress it with the standard library, stopping when the
    output would not fit on the disk (with ``DISK_MARGIN`` to spare) or when the user cancels."""
    import bz2
    import gzip
    import lzma

    opener: Any = {".gz": gzip.open, ".bz2": bz2.open, ".xz": lzma.open}[path.suffix.lower()]
    name = Path(path.name[: -len(path.suffix)]).name or "file"
    try:
        room = max(0, shutil.disk_usage(target).free - DISK_MARGIN)
    except OSError:
        room = None
    written = 0
    try:
        with opener(path, "rb") as src, open(target / name, "wb") as dst:
            while chunk := src.read(1 << 20):
                if abort_event is not None and abort_event.is_set():
                    raise ArchiveError("Canceled.")
                written += len(chunk)
                if room is not None and written > room:
                    raise ArchiveError(f"The file would unpack to more than the {room / 1e9:.1f} GB that is free here.")
                dst.write(chunk)
    except (OSError, EOFError, lzma.LZMAError, zlib.error) as error:
        raise ArchiveError(f"Could not read the compressed file: {error}") from error
    return 1


def _extract_py7zr(path: Path, target: Path, password: str) -> int:
    import py7zr

    try:
        with py7zr.SevenZipFile(path, mode="r", password=password or None) as archive:
            if archive.needs_password() and not password:
                raise NeedPassword("The archive needs a password.")
            root = target.resolve()
            members = archive.list()
            for member in members:
                if _unsafe_member(member.filename, root) or getattr(member, "is_symlink", False):
                    raise ArchiveError(f"Unsafe entry in archive: {member.filename}")
            _check_budget(target, len(members), sum(int(m.uncompressed or 0) for m in members))
            archive.extractall(path=target)  # noqa: S202 (members checked above)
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


def _run_tool(args: list[str], abort_event: Any, timeout: float = 3600.0, stdin_text: str | None = None) -> tuple:
    """Run an extractor and wait for it. ``stdin_text`` is typed to the program when it asks (used for passwords, so
    they never appear in the process list)."""
    try:
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL if stdin_text is None else subprocess.PIPE,
            text=True,
            errors="replace",
        )
    except OSError as error:
        raise ArchiveError(f"Could not start the extractor: {error}") from error
    deadline = time.monotonic() + timeout
    pending_input = stdin_text
    while True:
        try:
            out, _ = proc.communicate(input=pending_input, timeout=0.5)
            return proc.returncode, out or ""
        except subprocess.TimeoutExpired:
            pending_input = None  # already handed to the pipe by the first call
            if abort_event is not None and abort_event.is_set():
                proc.kill()
                proc.communicate()
                raise ArchiveError("Canceled.") from None
            if time.monotonic() > deadline:
                proc.kill()
                proc.communicate()
                raise ArchiveError("The extractor ran too long.") from None


def _classify_tool_failure(out: str) -> ArchiveError:
    low = out.lower()
    if any(
        w in low
        for w in (
            "wrong password",
            "enter password",
            "incorrect password",
            "encrypted file",
            "cannot open encrypted",
            "checksum error in the encrypted",
            "password is incorrect",
        )
    ):
        return NeedPassword("The archive needs a password, or the password is wrong.")
    if any(w in low for w in ("unexpected end of archive", "missing volume", "next volume", "cannot find volume")):
        return MissingParts("Some parts of the archive are missing.")
    tail = [line for line in out.strip().splitlines() if line.strip()][-1:] or ["unknown error"]
    return ArchiveError(f"The extractor failed: {tail[0].strip()[:200]}")


def _typed(password: str) -> str | None:
    """What to type when 7-Zip asks for the password (nothing for an archive that has none)."""
    return f"{password}\n" if password else None


def _listing_failed(code: int, out: str) -> None:
    """A listing that failed is not a reason to extract blind: only "needs a password" (encrypted headers hide the
    names; the extractor will ask) is let through. Anything else is refused with the tool's own message."""
    error = _classify_tool_failure(out)
    if not isinstance(error, NeedPassword):
        raise error


def _precheck_listing(seven: str, first: Path, target: Path, password: str, abort_event) -> None:
    """Read the member list with ``7z l -slt`` before anything is written: refuse unsafe names and an oversized
    result. A listing that cannot be read is refused, unless the archive only needs a password."""
    args = [seven, "l", "-slt", "-ba", "--", str(first)]
    code, out = _run_tool(args, abort_event, timeout=300.0, stdin_text=_typed(password))
    if code not in (0, 1):
        return _listing_failed(code, out)
    root = target.resolve()
    count, total = 0, 0
    for block in out.replace("\r", "").split("\n\n"):
        fields = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        name = fields.get("Path")
        if not name:
            continue
        count += 1
        if _unsafe_member(name.replace("\\", "/"), root):
            raise ArchiveError(f"Unsafe entry in archive: {name}")
        try:
            total += int(fields.get("Size") or 0)
        except ValueError:
            pass
    _check_budget(target, count, total)


def _unrar_password(password: str) -> tuple[str, str | None]:
    """The ``-p`` switch for ``unrar`` and what to type to it. ``-p`` with no value makes unrar ask for the password,
    and when its input is a pipe it reads the answer from there (``GetPasswordText`` in the RAR source), so the
    password is never on the command line, where any local user could read it in the process list.
    ``-p-`` means "no password, never ask"."""
    if not password:
        return "-p-", None
    return "-p", _typed(password.replace("\r", "").replace("\n", ""))


def _precheck_unrar(unrar: str, first: Path, target: Path, password: str, abort_event) -> None:
    """The same listing check for ``unrar`` (``lt`` prints "Name:", "Type:" and "Size:" lines per entry)."""
    switch, typed = _unrar_password(password)
    args = [unrar, "lt", "-idq", switch, "--", str(first)]
    code, out = _run_tool(args, abort_event, timeout=300.0, stdin_text=typed)
    if code not in (0, 1):
        return _listing_failed(code, out)
    root = target.resolve()
    count, total, name, kind = 0, 0, "", ""
    for line in out.replace("\r", "").split("\n") + ["Name: "]:  # the trailing marker closes the last entry
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key == "Name":
            if name:
                count += 1
                if kind.lower().startswith(("symlink", "hardlink", "junction")) or _unsafe_member(
                    name.replace("\\", "/"), root
                ):
                    raise ArchiveError(f"Unsafe entry in archive: {name}")
            name, kind = value, ""
        elif key == "Type":
            kind = value
        elif key == "Size":
            try:
                total += int(value)
            except ValueError:
                pass
    _check_budget(target, count, total)


def _extract_tool(first: Path, target: Path, password: str, abort_event, seven: str | None, unrar: str | None) -> int:
    if seven:
        _precheck_listing(seven, first, target, password, abort_event)
        # 7-Zip asks for the password on its input when the archive is encrypted and none is on the command line, so
        # the password is typed to it instead of being passed as -p<password>, which any local user could read in
        # the process list.
        args = [seven, "x", "-y", "-bd", f"-o{target}", "--", str(first)]
        stdin_text = _typed(password)
    elif unrar and first.suffix.lower() == ".rar":
        _precheck_unrar(unrar, first, target, password, abort_event)
        switch, stdin_text = _unrar_password(password)  # typed to unrar, never on the command line
        args = [
            unrar,
            "x",
            "-y",
            "-idq",
            switch,
            "--",
            str(first),
            str(target) + os.sep,
        ]
    else:
        raise ArchiveError(
            "No extractor is installed. Install 7-Zip (7-zip.org) to extract RAR and multi-part archives."
        )
    code, out = _run_tool(args, abort_event, stdin_text=stdin_text)
    if code not in (0, 1):  # 1 is "finished, with warnings" for both 7-Zip and unrar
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
    last: ArchiveError | None = None
    try:
        for password in tries:
            if abort_event is not None and abort_event.is_set():
                raise ArchiveError("Canceled.")
            _clear(target)
            try:
                if kind == "zip":
                    try:
                        return _extract_zip(first, target, password)
                    except _UseTool as why:
                        if not seven:
                            raise ArchiveError(f"{why} Install 7-Zip (7-zip.org) to extract it.") from None
                        _clear(target)
                        return _extract_tool(first, target, password, abort_event, seven, unrar)
                if kind == "tar":
                    return _extract_tar(first, target, abort_event)
                if not aset.multipart and suffix in (".gz", ".bz2", ".xz"):
                    return _extract_single(first, target, abort_event)
                if suffix == ".7z" and not aset.multipart and not seven:
                    try:
                        import importlib.util

                        if importlib.util.find_spec("py7zr") is None:
                            raise ImportError
                    except ImportError:
                        raise ArchiveError(
                            "No extractor is installed. Install 7-Zip (7-zip.org) to extract 7z and RAR archives."
                        ) from None
                    return _extract_py7zr(first, target, password)
                return _extract_tool(first, target, password, abort_event, seven, unrar)
            except NeedPassword as error:
                last = error
                continue
        raise last or ArchiveError("Could not extract.")
    except ArchiveError:
        try:
            _clear(target)  # never leave a half-extracted folder behind
        except OSError:
            pass
        raise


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
