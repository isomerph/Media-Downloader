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
from typing import Optional

VIRUS_SCAN_OPTIONS = ["Risky files", "All files", "Off"]

# What "Risky files" covers: things that can run, or that carry things that run. Not video, audio or pictures.
RISKY_EXTENSIONS = {
    ".exe", ".msi", ".msix", ".appx", ".dll", ".sys", ".scr", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js",
    ".jse", ".wsf", ".hta", ".lnk", ".jar", ".apk", ".deb", ".rpm", ".appimage", ".dmg", ".pkg", ".whl", ".reg",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".cab", ".iso", ".img", ".vhd", ".vhdx",
    ".vmdk", ".qcow2", ".pdf", ".doc", ".docx", ".docm", ".xls", ".xlsx", ".xlsm", ".ppt", ".pptx", ".pptm", ".rtf",
    ".odt", ".ods", ".odp", ".epub", ".chm", ".bin", ".dat",
    ".url", ".msp", ".pif", ".scf", ".jnlp", ".psm1", ".sh", ".py", ".gadget",
}
_NEVER_SCANNED = {".part", ".ytdl", ".tmp", ".torrent"}


def scan_mode(rules: Optional[dict]) -> str:
    mode = (rules or {}).get("mode", VIRUS_SCAN_OPTIONS[0])
    return mode if mode in VIRUS_SCAN_OPTIONS else VIRUS_SCAN_OPTIONS[0]


def should_scan(rules: Optional[dict], file_path: str) -> bool:
    mode = scan_mode(rules)
    ext = Path(file_path).suffix.lower()
    if mode == "Off" or ext in _NEVER_SCANNED:
        return False
    return mode == "All files" or ext in RISKY_EXTENSIONS


@dataclass(frozen=True)
class Scanner:
    kind: str                 # "defender" | "clamav"
    path: str
    label: str


_cache_lock = threading.Lock()
_cached: Optional[object] = None          # Scanner, or False once looked for and not found


def _defender_path() -> Optional[str]:
    if sys.platform != "win32":
        return None
    program_data = os.environ.get("ProgramData", r"C:\ProgramData")
    platform_dir = Path(program_data) / "Microsoft" / "Windows Defender" / "Platform"
    candidates = []
    try:
        for child in sorted((p for p in platform_dir.iterdir() if p.is_dir()), reverse=True):
            candidates.append(child / "MpCmdRun.exe")          # the newest platform version first
    except OSError:
        pass
    candidates.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def find_scanner(refresh: bool = False) -> Optional[Scanner]:
    global _cached
    with _cache_lock:
        if _cached is not None and not refresh:
            return _cached or None
        found: Optional[Scanner] = None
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
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    proc.kill()


def _run(command, abort_event, timeout):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                            creationflags=flags)
    deadline = time.monotonic() + timeout
    while True:
        try:
            out, _ = proc.communicate(timeout=0.25)
            return proc.returncode, out or ""
        except subprocess.TimeoutExpired:
            if (abort_event is not None and abort_event.is_set()) or time.monotonic() > deadline:
                _kill_tree(proc)
                out, _ = proc.communicate()
                return None, out or ""


_DEFENDER_THREAT = re.compile(r"^\s*Threat\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_DEFENDER_FOUND = re.compile(r"found\s+(\d+)\s+threat", re.IGNORECASE)


def _judge_defender(code, output: str) -> dict:
    names = _DEFENDER_THREAT.findall(output)
    found = _DEFENDER_FOUND.search(output)
    no_threats = re.search(r"found\s+no\s+threats", output, re.IGNORECASE)
    if names or (found and int(found.group(1)) > 0):
        return {"status": "infected", "detail": ", ".join(dict.fromkeys(names)) or "a threat was found"}
    if code == 0 or no_threats:
        return {"status": "clean", "detail": ""}
    return {"status": "error", "detail": (output.strip().splitlines() or ["the scan did not finish"])[-1][:200]}


def _judge_clamav(code, output: str) -> dict:
    infected = re.findall(r"^.*:\s+(\S.*?)\s+FOUND\s*$", output, re.MULTILINE)
    if infected or code == 1:
        return {"status": "infected", "detail": ", ".join(dict.fromkeys(infected)) or "a threat was found"}
    if code == 0:
        return {"status": "clean", "detail": ""}
    return {"status": "error", "detail": (output.strip().splitlines() or ["the scan did not finish"])[-1][:200]}


def scan_file(path: str, abort_event: Optional[threading.Event] = None, timeout: float = 900.0,
              scanner: Optional[Scanner] = None) -> dict:
    """Scan one file. Never raises: problems come back as status "error" or "unavailable"."""
    scanner = scanner or find_scanner()
    if scanner is None:
        return {"status": "unavailable", "scanner": "", "detail": "No virus scanner was found "
                "(Microsoft Defender on Windows, or ClamAV)."}
    if not os.path.exists(path):
        # Real-time protection often quarantines a malicious file the moment it lands.
        return {"status": "removed", "scanner": scanner.label,
                "detail": "The file is gone: your antivirus removed it as soon as it was saved."}
    if scanner.kind == "defender":
        command = [scanner.path, "-Scan", "-ScanType", "3", "-File", os.path.abspath(path), "-DisableRemediation"]
        judge = _judge_defender
    else:
        command = [scanner.path, "--no-summary", os.path.abspath(path)]
        judge = _judge_clamav
    try:
        code, output = _run(command, abort_event, timeout)
    except OSError as exc:
        return {"status": "error", "scanner": scanner.label, "detail": str(exc)}
    if code is None:
        stopped = abort_event is not None and abort_event.is_set()
        return {"status": "error", "scanner": scanner.label,
                "detail": "The scan was cancelled." if stopped else "The scan took too long and was stopped."}
    if not os.path.exists(path):
        return {"status": "removed", "scanner": scanner.label,
                "detail": "The file was removed while it was being scanned."}
    result = judge(code, output)
    result["scanner"] = scanner.label
    return result
