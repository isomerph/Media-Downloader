"""Send finished files to a cloud service through rclone. Qt-free.

rclone is a separate program that already speaks to Google Drive, OneDrive, Dropbox, S3 and many more, and keeps its own
logins in its own config file (set up once with ``rclone config``). This app never sees a password or token: it only
runs ``rclone copyto`` (or ``moveto``) with an argument list, never through a shell, and only to a remote name that
``rclone listremotes`` reports, so a settings value cannot turn into an option or point at a remote you did not set up.
"""

from __future__ import annotations

import os
import posixpath
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

LIST_TIMEOUT = 20.0
UPLOAD_TIMEOUT = 6 * 3600.0
MODES = ("copy", "move")


class RcloneError(Exception):
    pass


def find_rclone(which: Callable[[str], str | None] = shutil.which, env: dict | None = None) -> str:
    """Path of rclone, or an empty string. Looks on PATH first, then where winget puts it."""
    found = which("rclone")
    if found:
        return found
    if sys.platform.startswith("win"):
        env_map = os.environ if env is None else env
        local = env_map.get("LocalAppData", "")
        if local:
            link = Path(local) / "Microsoft" / "WinGet" / "Links" / "rclone.exe"
            if link.is_file():
                return str(link)
            packages = Path(local) / "Microsoft" / "WinGet" / "Packages"
            if packages.is_dir():
                for hit in sorted(packages.glob("Rclone.Rclone*/**/rclone.exe")):
                    return str(hit)
    return ""


def _flags() -> dict:
    if sys.platform.startswith("win"):
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _quiet_env() -> dict:
    env = dict(os.environ)
    # An encrypted config must fail, not wait for a prompt nobody can see.
    env["RCLONE_ASK_PASSWORD"] = "false"  # noqa: S105 - turns a prompt off; it is not a password
    return env


def list_remotes(binary: str | None = None, run: Callable | None = None) -> list[str]:
    """The remote names set up in rclone, without the trailing colon. Raises RcloneError."""
    binary = binary if binary is not None else find_rclone()
    if not binary:
        raise RcloneError("rclone is not installed.")
    run = run or subprocess.run
    try:
        done = run(
            [binary, "listremotes"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=LIST_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env=_quiet_env(),
            check=False,
            **_flags(),
        )
    except subprocess.TimeoutExpired:
        raise RcloneError("rclone took too long to answer.") from None
    except OSError as exc:
        raise RcloneError(f"Could not start rclone: {exc}") from exc
    if done.returncode != 0:
        raise RcloneError(_first_line(done.stderr) or "rclone could not read its config.")
    return [line.strip().rstrip(":") for line in (done.stdout or "").splitlines() if line.strip().endswith(":")]


def _first_line(text: str | None) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:300]
    return ""


def parse_destination(text: str, remotes: list[str]) -> tuple[str, str]:
    """Split ``name:folder/sub`` into (remote name, folder). The name must be one of ``remotes``. Raises RcloneError."""
    text = (text or "").strip()
    if ":" not in text:
        raise RcloneError("Choose a cloud destination such as  mydrive:Downloads")
    name, _, folder = text.partition(":")
    if name not in remotes:
        raise RcloneError(f"'{name}' is not a remote set up in rclone. Run rclone config to add it.")
    folder = folder.replace("\\", "/").strip("/")
    if "\x00" in folder or any(part == ".." for part in folder.split("/")):
        raise RcloneError("The folder cannot contain '..'.")
    return name, folder


def parse_site_folders(text: str) -> dict[str, str]:
    """``site=folder`` lines to ``{site: folder}``. A site is a host name (``example.com``; it also covers its
    sub-domains), lower case and without ``www.``. Blank lines, ``#`` comments, lines without ``=``, an empty site or
    folder and any folder containing ``..`` are ignored."""
    found: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        site, _, folder = line.partition("=")
        site = site.strip().lower().removeprefix("www.")
        folder = folder.replace("\\", "/").strip().strip("/")
        if not site or not folder or "\x00" in folder or any(part == ".." for part in folder.split("/")):
            continue
        found[site] = folder
    return found


def site_destination(destination: str, host: str, site_folders: dict[str, str]) -> str:
    """``destination`` with the folder chosen for this site added at the end (``mydrive:Downloads`` plus
    ``example.com=Videos`` gives ``mydrive:Downloads/Videos``). The most specific match wins; no match keeps it as is."""
    host = (host or "").strip().lower().removeprefix("www.")
    best = ""
    for site in site_folders:
        if (host == site or host.endswith("." + site)) and len(site) > len(best):
            best = site
    if not best or not destination:
        return destination
    sep = "" if destination.endswith((":", "/")) else "/"
    return destination + sep + site_folders[best]


def build_upload_command(binary: str, file_path: str, remote: str, folder: str, mode: str = "copy") -> list[str]:
    """The argument list for one upload. The destination always starts with the remote name, never with a dash."""
    verb = "moveto" if mode == "move" else "copyto"
    target = posixpath.join(folder, os.path.basename(file_path)) if folder else os.path.basename(file_path)
    return [binary, verb, "--retries", "3", "--low-level-retries", "10", file_path, f"{remote}:{target}"]


CHECK_TIMEOUT = 20.0


def check_remote(
    destination: str,
    binary: str | None = None,
    run: Callable | None = None,
    remotes: list[str] | None = None,
    timeout: float = CHECK_TIMEOUT,
) -> tuple[bool, str]:
    """Really talk to the remote: ``rclone lsd <remote>: --max-depth 0``. Returns ``(ok, one short line)``; never raises.

    Only the remote itself is tested, not the folder (an upload creates a missing folder). A failure is reported as
    a failure: a remote that is merely listed in the rclone config does not count as reachable."""
    try:
        binary = binary if binary is not None else find_rclone()
        if not binary:
            return False, "rclone is not installed."
        known = remotes if remotes is not None else list_remotes(binary, run)
        remote, _folder = parse_destination(destination if ":" in destination else destination + ":", known)
        done = (run or subprocess.run)(
            [binary, "lsd", f"{remote}:", "--max-depth", "0"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=_quiet_env(),
            check=False,
            **_flags(),
        )
    except RcloneError as exc:
        return False, str(exc)
    except subprocess.TimeoutExpired:
        return False, f"No answer from '{destination.split(':')[0]}' after {timeout:g} seconds."
    except OSError as exc:
        return False, f"Could not start rclone: {exc}"
    if done.returncode != 0:
        from core.system.diagnostics_bundle import redact_log_text

        line = redact_log_text(_first_line(done.stderr)) or f"rclone stopped with code {done.returncode}."
        return False, line
    return True, f"Reachable: {remote}"


def upload_file(
    file_path: str,
    destination: str,
    mode: str = "copy",
    binary: str | None = None,
    run: Callable | None = None,
    remotes: list[str] | None = None,
) -> tuple[bool, str]:
    """Upload one finished file. Returns (ok, message); never raises."""
    try:
        binary = binary if binary is not None else find_rclone()
        if not binary:
            return False, "rclone is not installed."
        if not file_path or not os.path.isfile(file_path):
            return False, "The finished file is not there any more."
        known = remotes if remotes is not None else list_remotes(binary, run)
        remote, folder = parse_destination(destination, known)
        command = build_upload_command(binary, file_path, remote, folder, mode if mode in MODES else "copy")
        done = (run or subprocess.run)(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=UPLOAD_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env=_quiet_env(),
            check=False,
            **_flags(),
        )
    except RcloneError as exc:
        return False, str(exc)
    except subprocess.TimeoutExpired:
        return False, "The upload took too long and was stopped."
    except OSError as exc:
        return False, f"Could not start rclone: {exc}"
    if done.returncode != 0:
        return False, _first_line(done.stderr) or f"rclone stopped with code {done.returncode}."
    return True, f"{remote}:{folder}".rstrip(":") if not folder else f"{remote}:{folder}"
