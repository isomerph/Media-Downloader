"""
Developer tool: renders every page of the real app to PNG files, for
design review.

    python ui_screenshot.py OUT_DIR [--size WIDTHxHEIGHT] [--dark]

Options:
    --size WxH   Render at this size only. Default renders *both*
                 1280x820 and 1024x680 — the app shell's navigation
                 and top bar are reviewed at both sizes.
    --dark       Render with the dark theme applied.

Runs headless (QT_QPA_PLATFORM=offscreen is set if unset). Uses a fake,
already-checked link so the Download page shows its "link detected"
state. Patches save_history so your real history file is never touched,
and disables every startup timer that would otherwise hit the network
or open a modal (update checks, dependency check, queue restore).

Not imported by the app and not shipped in the frozen build.
"""

import os
import sys
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

FAKE_CHECK_RESULT = {
    "valid": True, "is_playlist": False,
    "info": {"title": "Sample video title that is fairly long to test wrapping", "uploader": "Channel",
             "view_count": 1200, "duration_string": "12:34"},
    "resolutions": [2160, 1080, 720], "audio_formats": [], "like_count": 10, "upload_date": "20250101",
    "video_id": "abc", "website": "YouTube",
    "formats": [
        {"format_id": "v", "vcodec": "avc1", "acodec": "none", "height": 1080, "fps": 60, "filesize": 1000, "tbr": 4500},
        {"format_id": "a", "vcodec": "none", "acodec": "mp4a", "filesize": 100},
    ],
}


def _parse_size(arg: str) -> tuple:
    width, height = arg.split("x")
    return int(width), int(height)


def main(argv) -> int:
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)

    # Phase 2: --size overrides; otherwise render both approved sizes.
    if "--size" in argv:
        sizes = [_parse_size(argv[argv.index("--size") + 1])]
    else:
        sizes = [(1280, 820), (1024, 680)]

    dark = "--dark" in argv
    suffix = "-dark" if dark else ""

    app = QApplication(argv)
    with patch("history_widget.save_history", return_value=True):
        import main as app_main
        # Startup timers open modal dialogs (missing-FFmpeg check, restore-queue prompt)
        # and hit the network (update checks); none of that belongs in a screenshot run.
        quiet = ("_startup_dependency_check", "_check_saved_queue_state",
                 "_maybe_auto_check_ytdlp_update", "_maybe_auto_check_app_update")
        patches = [patch.object(app_main.DownloaderWindow, name, lambda self: None) for name in quiet]
        for p in patches:
            p.start()
        window = app_main.DownloaderWindow()
        window.resize(*sizes[0])
        window.show()
        if dark:
            window._apply_theme(True)
        for _ in range(5):
            app.processEvents()

        def run_now(fn, *args, on_done=None, on_error=None, **kwargs):
            on_done(FAKE_CHECK_RESULT)

        with patch("main.run_in_background", side_effect=run_now):
            window.url_text.setPlainText("https://youtube.com/watch?v=abc")
            window._scan_urls()
        for _ in range(5):
            app.processEvents()

        # Phase 2: exercise the queue badge so it appears in the shot.
        window.queue_manager.max_concurrent = 0
        window.queue_manager.enqueue(
            "https://example.test/one", {}, "Sample queued item", auto_start=False,
        )
        window.queue_manager.enqueue(
            "https://example.test/two", {}, "Second queued item", auto_start=False,
        )
        for _ in range(4):
            app.processEvents()

        for width, height in sizes:
            window.resize(width, height)
            for _ in range(4):
                app.processEvents()
            for name in ("download", "queue", "history", "tools", "settings"):
                window._show_page(name)
                for _ in range(4):
                    app.processEvents()
                window.grab().save(
                    str(out / f"{name}-{width}x{height}{suffix}.png")
                )
                print("saved", f"{name}-{width}x{height}{suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))