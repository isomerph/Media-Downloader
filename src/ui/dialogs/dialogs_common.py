"""Shared helpers for the secondary dialogs.

Split out of dialogs_basic.py; everything here is still importable from dialogs_basic."""

from PySide6.QtWidgets import (
    QLabel,
)


def _guarded(dialog, fn):
    """Wrap a worker callback so it does nothing once the dialog has been closed and freed
    (deleteLater runs when a dialog finishes, but a background task can still be running)."""

    def run(*args):
        try:
            from shiboken6 import isValid

            if not isValid(dialog):
                return None
        except ImportError:
            pass
        return fn(*args)

    return run


def _number_sort_key(text: str) -> float:
    """Sort key for labels like "1080p", "1080.0p" or "60": the number in them, 0 when there is none."""
    import re

    match = re.search(r"\d+(?:\.\d+)?", str(text))
    return float(match.group()) if match else 0.0


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


# Phase 6 item 1: actionable repair instructions per dependency.
# Keyed by the name that run_dependency_checks / run_diagnostic_checks
# puts in each result dict. Shown as an extra line under the failure
# detail so the user sees *what to do*, not just *what's wrong*.
_REPAIR_HINTS = {
    "yt-dlp": (
        "Update yt-dlp: in a source install run `pip install -U yt-dlp`; "
        "in a packaged build use Help \u2192 Check for yt-dlp Update. "
        "This app targets yt-dlp 2024.01.01 or newer."
    ),
    "yt-dlp test": (
        "Update yt-dlp: in a source install run `pip install -U yt-dlp`; "
        "in a packaged build use Help \u2192 Check for yt-dlp Update. "
        "This app targets yt-dlp 2024.01.01 or newer."
    ),
    "ffmpeg": (
        "Install FFmpeg 5.0 or newer, then place ffmpeg.exe and "
        "ffprobe.exe in the app's `bin\\` folder (Windows) or install "
        "via your package manager (macOS: `brew install ffmpeg`; "
        "Debian/Ubuntu: `sudo apt install ffmpeg`; Fedora: "
        "`sudo dnf install ffmpeg`). Windows builds: gyan.dev "
        "\u2192 release-essentials zip."
    ),
    "FFmpeg test": (
        "Install FFmpeg 5.0 or newer. Windows: gyan.dev "
        "release-essentials zip, then place ffmpeg.exe and ffprobe.exe "
        "in `bin\\`. macOS: `brew install ffmpeg`. Debian/Ubuntu: "
        "`sudo apt install ffmpeg`."
    ),
    "FFprobe": (
        "FFprobe ships with FFmpeg - installing FFmpeg installs it. "
        "Verify both `ffmpeg.exe` and `ffprobe.exe` are in `bin\\`."
    ),
    "FFprobe test": (
        "FFprobe ships with FFmpeg - installing FFmpeg installs it. "
        "Verify both `ffmpeg.exe` and `ffprobe.exe` are in `bin\\`."
    ),
    "aria2c": (
        "Optional. Improves speed on plain-file downloads. Download "
        "from https://aria2.github.io/ and place `aria2c.exe` in "
        "`bin\\`, or install via `brew install aria2` / "
        "`apt install aria2`. Everything works without it."
    ),
    "aria2c test": (
        "Optional. Download from https://aria2.github.io/ and place "
        "`aria2c.exe` in `bin\\`, or install via your package manager."
    ),
    "Deno": (
        "Optional. Needed only for sites that require a JavaScript "
        "runtime to resolve media URLs. Download from "
        "https://deno.land/ and place `deno.exe` in `bin\\`."
    ),
    "Node.js": (
        "Optional. Does the same job as Deno (version 20 or newer). Install it from https://nodejs.org/ "
        "or with `winget install OpenJS.NodeJS.LTS`."
    ),
    "Deno test": ("Optional. Download from https://deno.land/ and place `deno.exe` in `bin\\`."),
    "Download folder": (
        "Choose a folder you have write access to via Settings \u2192 Downloads \u2192 Default destination."
    ),
    "Internet test": (
        "Check your network connection, VPN, or proxy. If you're "
        "behind a proxy, set it in Advanced options \u2192 Network."
    ),
    "DNS test": (
        "DNS resolution failed. Try a different DNS resolver "
        "(1.1.1.1 or 8.8.8.8), or check whether a VPN or corporate "
        "network is interfering."
    ),
    "Website reachability test": (
        "The test website is unreachable. Check whether the site is up, or use a different URL in the test field above."
    ),
    "Proxy test": (
        "The proxy didn't respond. Verify the proxy URL in Advanced "
        "options \u2192 Network is correct and that the proxy service "
        "is running."
    ),
    "Cookie test": (
        "The cookies file couldn't be loaded. Re-export it from your "
        "browser (Netscape format) or use Tools \u2192 Log In & Save "
        "Cookies for an in-app login."
    ),
}


from core.downloads.services import (
    summarize_dependency_results as summarize_dependency_results,  # noqa: E402,F401  (logic lives in core)
)
