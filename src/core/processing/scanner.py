"""Virus scan of a finished download, using a scanner already on the computer.

Order of preference:

1. Microsoft Defender (Windows): the ``MpCmdRun.exe`` command-line tool. Free, already installed on every Windows PC,
   kept up to date by Windows, and documented by Microsoft. It is run with ``-DisableRemediation`` so it only reports;
   what happens to an infected file is the app's decision (see ``virus_scan_delete``).
2. ClamAV (``clamdscan`` or ``clamscan``), when installed: free and available on Linux, macOS and Windows.

Nothing is bundled and nothing is uploaded anywhere: the scan runs locally.
Result: ``{"status": "clean" | "infected" | "removed" | "error" | "unavailable", "scanner", "detail"}``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VIRUS_SCAN_OPTIONS = ["Risky files", "All files", "Off"]

# What "Risky files" covers: things that can run, or that carry things that run. Not video, audio or pictures.
RISKY_EXTENSIONS = {
    ".exe",
    ".msi",
    ".msix",
    ".appx",
    ".dll",
    ".sys",
    ".scr",
    ".com",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".vbe",
    ".js",
    ".jse",
    ".wsf",
    ".hta",
    ".lnk",
    ".jar",
    ".apk",
    ".deb",
    ".rpm",
    ".appimage",
    ".dmg",
    ".pkg",
    ".whl",
    ".reg",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".tgz",
    ".bz2",
    ".xz",
    ".zst",
    ".cab",
    ".iso",
    ".img",
    ".vhd",
    ".vhdx",
    ".vmdk",
    ".qcow2",
    ".pdf",
    ".doc",
    ".docx",
    ".docm",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".ppt",
    ".pptx",
    ".pptm",
    ".rtf",
    ".odt",
    ".ods",
    ".odp",
    ".epub",
    ".chm",
    ".bin",
    ".dat",
    ".url",
    ".msp",
    ".pif",
    ".scf",
    ".jnlp",
    ".psm1",
    ".sh",
    ".py",
    ".gadget",
    # More things that run or carry code: control panel / add-in files, web pages and SVG with scripts, OneNote,
    # macro-enabled Office templates, shortcuts and installers Windows runs without asking, rarer archives.
    ".cpl",
    ".ocx",
    ".msc",
    ".xll",
    ".one",
    ".html",
    ".htm",
    ".mht",
    ".mhtml",
    ".svg",
    ".xlsb",
    ".dotm",
    ".xlam",
    ".ppam",
    ".potm",
    ".sldm",
    ".wsh",
    ".ws",
    ".application",
    ".appref-ms",
    ".library-ms",
    ".searchconnector-ms",
    ".lzh",
    ".arj",
    ".ace",
    ".z",
    ".001",
}
_NEVER_SCANNED = {".part", ".ytdl", ".tmp", ".torrent", ".crdownload", ".opdownload", ".download", ".aria2"}


def scan_mode(rules: dict | None) -> str:
    mode = (rules or {}).get("mode", VIRUS_SCAN_OPTIONS[0])
    return mode if mode in VIRUS_SCAN_OPTIONS else VIRUS_SCAN_OPTIONS[0]


def should_scan(rules: dict | None, file_path: str) -> bool:
    mode = scan_mode(rules)
    ext = Path(file_path).suffix.lower()
    if mode == "Off" or ext in _NEVER_SCANNED:
        return False
    return mode == "All files" or ext in RISKY_EXTENSIONS


@dataclass(frozen=True)
class Scanner:
    kind: str  # "defender" | "clamav"
    path: str
    label: str


_cache_lock = threading.Lock()
_cached: Any = None  # Scanner, or False once looked for and not found


def _defender_path() -> str | None:
    if sys.platform != "win32":
        return None
    program_data = os.environ.get("ProgramData", r"C:\ProgramData")
    platform_dir = Path(program_data) / "Microsoft" / "Windows Defender" / "Platform"
    candidates = []

    def version(folder: Path):
        """4.18.2305.4-0 -> (4, 18, 2305, 4, 0): a plain text sort puts 4.18.9 above 4.18.24."""
        return tuple(int(n) for n in re.findall(r"\d+", folder.name))

    try:
        for child in sorted((p for p in platform_dir.iterdir() if p.is_dir()), key=version, reverse=True):
            candidates.append(child / "MpCmdRun.exe")  # the newest platform version first
    except OSError:
        pass
    candidates.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def find_scanner(refresh: bool = False) -> Scanner | None:
    global _cached
    with _cache_lock:
        if _cached is not None and not refresh:
            return _cached or None
        found: Scanner | None = None
        defender = _defender_path()
        if defender:
            found = Scanner("defender", defender, "Microsoft Defender")
        else:
            for name in ("clamdscan", "clamscan"):
                path = shutil.which(name)
                if path:
                    found = Scanner("clamav", path, "ClamAV")
                    break
        _cached = found or False
        return found


def reset_scanner_cache() -> None:
    global _cached
    with _cache_lock:
        _cached = None


def _kill_tree(proc) -> None:
    """Stop the scanner and anything it started (a .cmd wrapper leaves its child holding the output pipe)."""
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
    proc.kill()


def _run(command, abort_event, timeout):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    # stdin is redirected too: a windowed (no console) build has no valid stdin handle, and Windows then refuses to
    # start the scanner at all ("The handle is invalid").
    proc = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        creationflags=flags,
    )
    deadline = time.monotonic() + timeout
    while True:
        try:
            out, _ = proc.communicate(timeout=0.25)
            return proc.returncode, out or ""
        except subprocess.TimeoutExpired:
            if (abort_event is not None and abort_event.is_set()) or time.monotonic() > deadline:
                _kill_tree(proc)
                try:
                    out, _ = proc.communicate(timeout=5)  # a child that kept the pipe open must not hang us
                except subprocess.TimeoutExpired:
                    out = ""
                return None, out or ""


_DEFENDER_THREAT = re.compile(r"^\s*Threat\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_DEFENDER_FOUND = re.compile(r"found\s+(\d+)\s+threat", re.IGNORECASE)
_HRESULT = re.compile(r"0x8[0-9a-f]{7}", re.IGNORECASE)  # an error code, the same in every Windows language


def _judge_defender(code, output: str) -> dict:
    names = _DEFENDER_THREAT.findall(output)
    found = _DEFENDER_FOUND.search(output)
    no_threats = re.search(r"found\s+no\s+threats", output, re.IGNORECASE)
    if names or (found and int(found.group(1)) > 0):
        return {"status": "infected", "detail": ", ".join(dict.fromkeys(names)) or "a threat was found"}
    if code == 0 or no_threats:
        return {"status": "clean", "detail": ""}
    if "0x800106ba" in output.lower():
        return {
            "status": "unavailable",
            "detail": "Microsoft Defender is turned off (another antivirus is probably "
            "in charge), so it cannot scan on request.",
        }
    if code == 2 and not _HRESULT.search(output):
        # MpCmdRun exits with 2 when it found something. Its messages are in the Windows language, so the
        # English "found N threats" above is not always there.
        return {"status": "infected", "detail": "a threat was found"}
    return {"status": "error", "detail": (output.strip().splitlines() or ["the scan did not finish"])[-1][:200]}


def _judge_clamav(code, output: str) -> dict:
    infected = re.findall(r"^.*:\s+(\S.*?)\s+FOUND\s*$", output, re.MULTILINE)
    if infected or code == 1:
        return {"status": "infected", "detail": ", ".join(dict.fromkeys(infected)) or "a threat was found"}
    if code == 0:
        return {"status": "clean", "detail": ""}
    return {"status": "error", "detail": (output.strip().splitlines() or ["the scan did not finish"])[-1][:200]}


def _command(scanner: Scanner, path: str):
    full = os.path.abspath(path)
    if scanner.kind == "defender":
        return [scanner.path, "-Scan", "-ScanType", "3", "-File", full, "-DisableRemediation"], _judge_defender
    extra: list[str] = []
    if os.path.basename(scanner.path).lower().startswith("clamdscan") and sys.platform != "win32":
        extra = ["--fdpass"]  # hand the open file to the daemon, so it needs no read rights of its own
    return [scanner.path, "--no-summary", *extra, full], _judge_clamav


def scan_file(
    path: str, abort_event: threading.Event | None = None, timeout: float = 900.0, scanner: Scanner | None = None
) -> dict:
    """Scan one file. Never raises: problems come back as status "error" or "unavailable"."""
    scanner = scanner or find_scanner()
    if scanner is None:
        return {
            "status": "unavailable",
            "scanner": "",
            "detail": "No virus scanner was found (Microsoft Defender on Windows, or ClamAV).",
        }
    if not os.path.exists(path):
        # Real-time protection often quarantines a malicious file the moment it lands.
        return {
            "status": "removed",
            "scanner": scanner.label,
            "detail": "The file is gone: your antivirus removed it as soon as it was saved.",
        }
    if not os.path.exists(scanner.path):
        # Defender replaces its platform folder every month, and this app may have been running since before.
        scanner = find_scanner(refresh=True)
        if scanner is None:
            return {
                "status": "unavailable",
                "scanner": "",
                "detail": "The virus scanner that was found earlier is gone.",
            }
    command, judge = _command(scanner, path)
    try:
        code, output = _run(command, abort_event, timeout)
        if (
            scanner.kind == "clamav"
            and code == 2
            and "clamdscan" in os.path.basename(scanner.path).lower()
            and re.search(r"connect|socket|clamd", output, re.IGNORECASE)
        ):
            plain = shutil.which("clamscan")  # the daemon is not running: scan without it
            if plain:
                scanner = Scanner("clamav", plain, "ClamAV")
                command, judge = _command(scanner, path)
                code, output = _run(command, abort_event, timeout)
    except OSError as exc:
        return {"status": "error", "scanner": scanner.label, "detail": str(exc)}
    if code is None:
        stopped = abort_event is not None and abort_event.is_set()
        return {
            "status": "error",
            "scanner": scanner.label,
            "detail": "The scan was cancelled." if stopped else "The scan took too long and was stopped.",
        }
    if not os.path.exists(path):
        return {
            "status": "removed",
            "scanner": scanner.label,
            "detail": "The file was removed while it was being scanned.",
        }
    result = judge(code, output)
    result["scanner"] = scanner.label
    return result
