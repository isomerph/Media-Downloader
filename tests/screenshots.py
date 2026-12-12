"""U16: screenshot gate. Renders every main page in light and dark at two window sizes and compares with baselines.

    python tests/screenshots.py              compare with tests/screenshot_baselines/, write images to --out
    python tests/screenshots.py --update     replace the baselines (do this in the same commit as an intended change)
    python tests/screenshots.py --strict     exit 1 when any page differs by more than the tolerance

Informational first: without --strict the exit code is 0 and the differences are only reported. Baselines are made
on Linux with the bundled font, so differences on other systems are expected; compare on the same system.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"  # no fades: every image is the settled state
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

PAGES = ("download", "queue", "torrents", "history", "tools", "settings")
SIZES = ((1100, 720), (700, 520))
TOLERANCE = 0.01  # mean difference per channel, as a fraction of 255 (1%)


def render(out: Path) -> list[Path]:
    from unittest.mock import patch

    from PySide6.QtWidgets import QApplication

    import _testkit  # noqa: F401
    from main_patch import main_patch

    app = QApplication.instance() or QApplication([])
    from ui import main

    patchers = [
        patch("ui.queue_view.lists_history.save_history", return_value=True),
        main_patch("load_settings", return_value={"reduced_motion": True}),
        main_patch("save_settings", return_value=True),
        main_patch("backup_config", return_value=None),
        patch("core.downloads.state_store.save_queue_state", return_value=True),
    ]
    for p in patchers:
        p.start()
    try:
        win = main.DownloaderWindow()
        win.show()
        files = []
        for dark in (False, True):
            win._apply_theme(dark)
            for width, height in SIZES:
                win.resize(width, height)
                for name in PAGES:
                    win._show_page(name)
                    win.pages.setCurrentIndex(PAGES.index(name))
                    app.processEvents()
                    path = out / f"{name}-{'dark' if dark else 'light'}-{width}x{height}.png"
                    win.grab().save(str(path))
                    files.append(path)
        win.close()
        files += render_gallery(app, out)
        return files
    finally:
        for p in patchers:
            p.stop()


def render_gallery(app, out: Path) -> list[Path]:
    """The design-system gallery (every toolkit component in one page) in light and dark, so a change to a shared
    component shows up here even when no page uses it in the state that changed."""
    from ui.toolkit import ui_gallery

    gallery = ui_gallery.Gallery()
    gallery.show()
    files = []
    for name in ("light", "dark"):
        ui_gallery.apply(app, name)
        app.processEvents()
        path = out / f"gallery-{name}.png"
        gallery.grab().save(str(path))
        files.append(path)
    gallery.close()
    return files


def difference(a: Path, b: Path) -> float:
    """Mean per-channel difference between two images (1.0 = completely different; size change counts as 1.0)."""
    from PySide6.QtGui import QImage

    first, second = (
        QImage(str(a)).convertToFormat(QImage.Format_RGB32),
        QImage(str(b)).convertToFormat(QImage.Format_RGB32),
    )
    if first.size() != second.size():
        return 1.0
    total = 0
    pa, pb = bytes(first.constBits()), bytes(second.constBits())
    step = 4 * 3  # sample every third pixel: fast enough, still catches layout changes
    count = 0
    for i in range(0, len(pa) - 3, step):
        total += abs(pa[i] - pb[i]) + abs(pa[i + 1] - pb[i + 1]) + abs(pa[i + 2] - pb[i + 2])
        count += 3
    return total / (count * 255) if count else 0.0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--update", action="store_true", help="replace the baselines")
    parser.add_argument("--strict", action="store_true", help="exit 1 when a page differs")
    parser.add_argument("--out", default=str(ROOT / "screenshot-output"), help="where to write the new images")
    args = parser.parse_args(argv)
    baselines = ROOT / "tests" / "screenshot_baselines"
    out = baselines if args.update else Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    files = render(out)
    if args.update:
        print(f"updated {len(files)} baselines in {baselines}")
        return 0
    worst, bad = 0.0, []
    for path in files:
        base = baselines / path.name
        if not base.exists():
            print(f"NEW      {path.name} (no baseline)")
            continue
        d = difference(base, path)
        worst = max(worst, d)
        status = "DIFFERS " if d > TOLERANCE else "ok      "
        if d > TOLERANCE:
            bad.append(path.name)
        print(f"{status} {path.name}  {d * 100:.2f}%")
    print(f"{len(files)} images, {len(bad)} differ (tolerance {TOLERANCE * 100:.0f}%), largest {worst * 100:.2f}%")
    return 1 if (bad and args.strict) else 0


if __name__ == "__main__":
    sys.exit(main())
