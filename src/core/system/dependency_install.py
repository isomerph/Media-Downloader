"""Install the helper programs (FFmpeg, aria2c, Deno or Node.js) and make sure they are on PATH. Qt-free.

Windows uses winget, which Microsoft ships with Windows 10/11 and which puts the program on PATH itself; macOS uses
Homebrew when it is installed; on Linux the app only shows the command, because it needs administrator rights.
Nothing is downloaded by this program directly and nothing runs until the person has chosen the tool."""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Tool:
    key: str
    label: str
    binary: str
    required: bool
    winget: str
    brew: str
    apt: str


TOOLS: dict[str, Tool] = {
    "ffmpeg": Tool("ffmpeg", "FFmpeg", "ffmpeg", True, "Gyan.FFmpeg", "ffmpeg", "ffmpeg"),
    "aria2c": Tool("aria2c", "aria2", "aria2c", False, "aria2.aria2", "aria2", "aria2"),
    "deno": Tool("deno", "Deno", "deno", False, "DenoLand.Deno", "deno", ""),
    # An alternative to Deno for yt-dlp's JavaScript (version 20 or newer); offered only when neither is found.
    "node": Tool("node", "Node.js", "node", False, "OpenJS.NodeJS.LTS", "node", "nodejs"),
    # Not part of the start-up check: only offered from Settings > Automation when cloud upload is wanted.
    "rclone": Tool("rclone", "rclone (cloud upload)", "rclone", False, "Rclone.Rclone", "rclone", "rclone"),
}

# The names run_dependency_checks() uses, mapped to the tool keys here.
RESULT_NAMES = {"ffmpeg": "ffmpeg", "Deno": "deno", "Node.js": "node", "aria2c": "aria2c"}


def current_system() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def missing_tools(results: list) -> list[Tool]:
    """The installable tools whose check failed, required ones first."""
    # Deno and Node.js do the same job for yt-dlp: with either one working, neither is offered.
    runtime_ok = any(r.get("ok") for r in results if r.get("name") in ("Deno", "Node.js"))
    found = [
        TOOLS[RESULT_NAMES[r["name"]]]
        for r in results
        if r.get("name") in RESULT_NAMES and not r.get("ok") and not (runtime_ok and r["name"] in ("Deno", "Node.js"))
    ]
    return sorted(found, key=lambda t: (not t.required, t.label))


def install_command(tool: Tool, system: str | None = None, which: Callable[[str], str | None] = shutil.which):
    """The command that installs ``tool`` here, or None when the app should not run one."""
    system = system or current_system()
    if system == "windows" and which("winget"):
        return [
            "winget",
            "install",
            "--id",
            tool.winget,
            "-e",
            "--silent",
            "--accept-package-agreements",
            "--accept-source-agreements",
        ]
    if system == "macos" and which("brew"):
        return ["brew", "install", tool.brew]
    return None


def manual_command(tool: Tool, system: str | None = None) -> str:
    """The command to show the person when the app cannot run an installer itself."""
    system = system or current_system()
    if system == "windows":
        return f"winget install --id {tool.winget} -e"
    if system == "macos":
        return f"brew install {tool.brew}"
    return f"sudo apt install {tool.apt}" if tool.apt else "See https://deno.com for the install command"


def run_install(
    tool: Tool,
    system: str | None = None,
    runner: Callable = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[bool, str]:
    command = install_command(tool, system, which)
    if command is None:
        return False, f"Install {tool.label} yourself: {manual_command(tool, system)}"
    try:
        done = runner(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, check=False
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"Could not run the installer for {tool.label}: {error}"
    output = ((done.stdout or "") + (done.stderr or "")).strip().splitlines()
    # winget exits with this code when the program is already installed and up to date.
    already = done.returncode == -1978335189
    if done.returncode == 0 or already:
        return True, f"{tool.label} installed"
    return False, f"{tool.label}: installer exited with code {done.returncode}" + (
        f" ({output[-1][:160]})" if output else ""
    )


def path_contains(directory: str, path_value: str) -> bool:
    wanted = os.path.normcase(os.path.normpath(directory)).rstrip("\\/")
    return any(os.path.normcase(os.path.normpath(p)).rstrip("\\/") == wanted for p in path_value.split(os.pathsep) if p)


def known_folders(tool: Tool, env: Mapping[str, str] | None = None) -> list[str]:
    """Places an installer is known to put ``tool`` that may not be on PATH yet (Windows)."""
    env = os.environ if env is None else env
    local, home, programs = env.get("LOCALAPPDATA", ""), env.get("USERPROFILE", ""), env.get("ProgramFiles", "")
    patterns = [
        os.path.join(local, "Microsoft", "WinGet", "Links"),
        os.path.join(local, "Microsoft", "WinGet", "Packages", f"{tool.winget}*", "**", "bin"),
        os.path.join(home, f".{tool.key}", "bin"),
        os.path.join(programs, tool.label, "bin"),
    ]
    out: list[str] = []
    for pattern in patterns:
        out.extend(sorted(glob.glob(pattern, recursive=True)) if "*" in pattern else [pattern])
    return [p for p in out if p]


def find_installed_folder(tool: Tool, env: Mapping[str, str] | None = None) -> str | None:
    """A folder that holds the program but is not on PATH, or None."""
    names = (tool.binary + ".exe", tool.binary)
    path_value = (os.environ if env is None else env).get("PATH", "")
    for folder in known_folders(tool, env):
        if any(os.path.isfile(os.path.join(folder, n)) for n in names) and not path_contains(folder, path_value):
            return folder
    return None


def merge_path(existing: str, directory: str) -> str:
    """``existing`` with ``directory`` added at the end, unchanged if it is already there."""
    if path_contains(directory, existing):
        return existing
    return (existing.rstrip(os.pathsep) + os.pathsep if existing else "") + directory


def add_to_user_path(
    directory: str, read: Callable[[], str] | None = None, write: Callable[[str], None] | None = None
) -> bool:
    """Add ``directory`` to the current user's PATH (Windows). True if it is there afterwards."""
    if read is None or write is None:
        if current_system() != "windows":
            return False
        read, write = _registry_read, _registry_write
    current = read()
    merged = merge_path(current, directory)
    if merged != current:
        write(merged)
    return True


def use_in_this_process(directory: str) -> None:
    """Make a freshly installed program findable right now, without restarting the app."""
    os.environ["PATH"] = merge_path(os.environ.get("PATH", ""), directory)


def _registry_read() -> str:  # pragma: no cover - Windows only
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ) as key:
            return str(winreg.QueryValueEx(key, "Path")[0])
    except FileNotFoundError:
        return ""


def _registry_write(value: str) -> None:  # pragma: no cover - Windows only
    import ctypes
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, value)
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
