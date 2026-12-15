"""How slow is the History page with a lot of entries? (roadmap item UI10)

    QT_QPA_PLATFORM=offscreen python benchmarks/benchmark_history.py [sizes...]

For each size it builds the page from synthetic entries and times: opening the page, typing a search, changing a filter,
and switching to the table view. Times are wall-clock on this machine; compare runs on the same machine only."""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from PySide6.QtWidgets import QApplication  # noqa: E402

import _testkit  # noqa: E402,F401
from ui.queue_view import lists_history  # noqa: E402


def entries(count: int) -> list[dict]:
    rng = random.Random(1)
    sites = ["youtube", "vimeo", "soundcloud", "twitch", "bandcamp", "reddit"]
    return [
        {
            "id": f"{i:08x}",
            "title": f"Sample video number {i} about topic {rng.randint(0, 500)}",
            "url": f"https://{sites[i % len(sites)]}.test/watch?v={i}",
            "website": sites[i % len(sites)],
            "status": "Done" if i % 9 else "Failed",
            "timestamp": 1_700_000_000 + i * 60,
            "file_path": f"/downloads/{i}.mp4",
            "size_bytes": rng.randint(1_000_000, 900_000_000),
            "duration": rng.randint(30, 7200),
            "tags": [],
        }
        for i in range(count)
    ]


def timed(fn) -> float:
    start = time.perf_counter()
    fn()
    return (time.perf_counter() - start) * 1000


def measure(app, size: int) -> tuple:
    data = entries(size)
    lists_history.load_history = lambda: [dict(e) for e in data]
    start = time.perf_counter()
    widget = lists_history.HistoryWidget()
    open_ms = (time.perf_counter() - start) * 1000
    widget.show()
    app.processEvents()

    def search():
        widget.search_edit.blockSignals(True)  # the box waits for a typing pause; measure the refresh itself
        widget.search_edit.setText("topic 4")
        widget.search_edit.blockSignals(False)
        widget._refresh()
        app.processEvents()

    def filter_failed():
        widget.search_edit.clear()
        widget.status_filter.setCurrentIndex(max(widget.status_filter.findData("Failed"), 0))
        app.processEvents()

    def table():
        widget._switch_view(widget.VIEW_TABLE)
        app.processEvents()

    result = (open_ms, timed(search), timed(filter_failed), timed(table))
    widget.deleteLater()
    app.processEvents()
    return result


def main(sizes: list[int]) -> int:
    app = QApplication.instance() or QApplication([])
    print(f"{'entries':>8} {'open ms':>9} {'search ms':>10} {'filter ms':>10} {'table ms':>9}")
    for size in sizes:
        o, s, f, t = measure(app, size)
        print(f"{size:>8} {o:>9.0f} {s:>10.0f} {f:>10.0f} {t:>9.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main([int(a) for a in sys.argv[1:]] or [1000, 10000, 50000]))
