"""``--self-test``: start the program as far as it can go without a user, and say what it found.

Run it from a built package to prove the bundle starts: the packaged exe finds its modules, resources and tools,
settings validate, and the main window builds and shows each page. It uses the offscreen Qt platform, keeps settings,
history and the queue in memory (nothing is read from or written to the user's data), and never touches the network.
Exit code 0 when no check failed; a missing optional tool is only a warning."""

from __future__ import annotations

import os
import platform
import sys
import time
from unittest.mock import patch

PAGES = ("download", "queue", "history", "torrents", "feeds", "tools", "settings")


def _line(kind: str, text: str) -> None:
    print(f"[{kind}] {text}", flush=True)


def run() -> int:
    failures: list[str] = []

    def check(name: str, fn) -> None:
        try:
            detail = fn()
        except Exception as exc:  # noqa: BLE001 - a self test reports every kind of failure
            failures.append(name)
            _line("FAIL", f"{name}: {type(exc).__name__}: {exc}")
        else:
            _line("ok", f"{name}{': ' + str(detail) if detail else ''}")

    def warn_if_missing(name: str, found) -> None:
        _line("ok" if found else "warn", f"{name}: {found or 'not found (optional)'}")

    from core.base import __version__

    _line("ok", f"Media Downloader Ultra {__version__}; Python {platform.python_version()} on {platform.platform()}")
    _line("ok", "running from a bundle" if getattr(sys, "frozen", False) else "running from source")

    def modules():
        import PySide6
        import yt_dlp

        return f"PySide6 {PySide6.__version__}, yt-dlp {yt_dlp.version.__version__}"

    check("required packages", modules)

    def login_storage():
        from core.net.logins import storage_status

        kind, text = storage_status()
        return f"{kind}: {text}"  # opens the keychain backend: a packaged build that lost it shows up as "file"

    check("login storage", login_storage)

    def resources():
        from core.constants import APP_ICON_PATH
        from core.system.integration import extension_dir

        missing = [str(p) for p in (APP_ICON_PATH, extension_dir() / "manifest.json") if not os.path.exists(p)]
        if missing:
            raise FileNotFoundError("missing: " + ", ".join(missing))
        return "icon and browser extension found"

    check("bundled resources", resources)

    def settings():
        from core.base import validate_settings

        out = validate_settings({})
        if not out:
            raise ValueError("no defaults")
        return f"{len(out)} settings validate"

    check("settings defaults", settings)

    from core.processing.archives import find_seven_zip
    from core.utils import find_ffmpeg

    warn_if_missing("ffmpeg", find_ffmpeg())
    warn_if_missing("7-Zip", find_seven_zip())
    try:
        import libtorrent

        _line("ok", f"libtorrent {libtorrent.__version__}")
    except ImportError:
        _line("warn", "libtorrent: not installed (torrents are off)")

    def window():
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        os.environ.setdefault("MD_REDUCED_MOTION", "1")
        from ui import main

        patches = [
            patch.object(main, "load_settings", return_value={}),
            patch.object(main, "save_settings", return_value=True),
            patch.object(main, "backup_config", return_value=None),
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ]
        for p in patches:
            p.start()
        try:
            app = main.QApplication.instance() or main.QApplication(sys.argv[:1])
            win = main.DownloaderWindow()
            shown = []
            for name in PAGES:
                win._show_page(name)
                end = time.monotonic() + 0.1
                while time.monotonic() < end:
                    app.processEvents()
                shown.append(name)
            win._force_exit = True
            win.close()
            return "built and showed " + ", ".join(shown)
        finally:
            for p in patches:
                p.stop()

    check("main window", window)

    if failures:
        _line("FAIL", f"{len(failures)} check(s) failed: {', '.join(failures)}")
        return 1
    _line("ok", "self test passed")
    return 0
