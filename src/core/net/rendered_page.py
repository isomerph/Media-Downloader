"""Read a page after its scripts have run, using a browser that is already installed.

Some pages build their links with JavaScript, so a plain request sees none. Edge (part of Windows 10 and 11), Chrome,
Chromium and Brave can print the finished page from the command line, so nothing is downloaded and no library is
added. The browser runs hidden with a throw-away profile (no cookies, no extensions, no sign-ins) and is stopped
after a time limit. Qt-free.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlparse

RENDER_TIMEOUT = 40.0
VIRTUAL_TIME_MS = 8000
MAX_RENDERED_BYTES = 8 * 1024 * 1024

_WINDOWS_RELATIVE = (
    r"Microsoft\Edge\Application\msedge.exe",
    r"Google\Chrome\Application\chrome.exe",
    r"BraveSoftware\Brave-Browser\Application\brave.exe",
    r"Chromium\Application\chrome.exe",
)
_MAC_APPS = (
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
_POSIX_NAMES = (
    "microsoft-edge",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "brave-browser",
)


class RenderError(Exception):
    pass


def find_browser(
    env: Mapping[str, str] | None = None, platform: str | None = None, exists=os.path.isfile, which=shutil.which
) -> str:
    """Path of an installed Chromium-family browser, or an empty string."""
    env_map: Mapping[str, str] = os.environ if env is None else env
    platform = platform or sys.platform
    if platform.startswith("win"):
        roots = [env_map.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
        for relative in _WINDOWS_RELATIVE:
            for root in roots:
                if root and exists(str(Path(root) / relative)):
                    return str(Path(root) / relative)
        return ""
    if platform == "darwin":
        return next((p for p in _MAC_APPS if exists(p)), "")
    for name in _POSIX_NAMES:
        found = which(name)
        if found:
            return found
    return ""


def build_command(
    browser: str, url: str, profile_dir: str, proxy: str = "", budget_ms: int = VIRTUAL_TIME_MS
) -> list[str]:
    command = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--mute-audio",
        "--incognito",
        f"--user-data-dir={profile_dir}",
        f"--virtual-time-budget={int(budget_ms)}",
    ]
    if proxy:
        command.append(f"--proxy-server={proxy}")
    command += ["--dump-dom", "--", url]
    return command


def render_html(
    url: str,
    options: dict | None = None,
    timeout: float = RENDER_TIMEOUT,
    browser: str | None = None,
    run: Callable | None = None,
) -> str:
    """The page's HTML after its scripts ran. Raises RenderError with a plain reason."""
    from core.utils import _is_public_http_url

    try:
        parts = urlparse(url.strip())
    except ValueError:
        raise RenderError("Enter a web address that starts with http:// or https://") from None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise RenderError("Enter a web address that starts with http:// or https://")
    proxy = str((options or {}).get("proxy") or "").strip()
    if not proxy:  # with a proxy the proxy decides; otherwise keep the app's rule against private addresses
        safe, reason = _is_public_http_url(url.strip())
        if not safe:
            raise RenderError(f"That address is not allowed: {reason}")
    browser = browser if browser is not None else find_browser()
    if not browser:
        raise RenderError(
            "No Edge, Chrome, Chromium or Brave was found. Install one (Edge comes with Windows 10 and 11) "
            "to read pages that build their links with JavaScript."
        )
    run = run or subprocess.run
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
    with tempfile.TemporaryDirectory(prefix="mdu-render-") as profile:
        try:
            done = run(
                build_command(browser, url.strip(), profile, proxy),
                capture_output=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                creationflags=flags,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise RenderError("The browser took too long to load the page.") from None
        except OSError as exc:
            raise RenderError(f"Could not start the browser: {exc}") from exc
    body = (done.stdout or b"")[:MAX_RENDERED_BYTES]
    text = body.decode("utf-8", "replace").strip()
    if not text:
        raise RenderError("The browser returned an empty page.")
    return text
