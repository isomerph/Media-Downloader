"""How slow is saving and loading History in its SQLite file? (roadmap item 56)

    python benchmarks/benchmark_history_storage.py [sizes...]

Uses a throwaway database. Times are wall-clock on this machine; compare runs on the same machine only.
The history is capped at HISTORY_LIMIT_ROWS, so the largest size that matters is that cap."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import _testkit  # noqa: E402,F401
import core.base as base  # noqa: E402


def main(sizes: list[int]) -> None:
    base.HISTORY_PATH = pathlib.Path(tempfile.mkdtemp()) / "history.json"
    entries = [
        {
            "id": f"{i:08x}",
            "date": "2026-12-19",
            "status": "Done",
            "url": f"https://example.test/{i}",
            "title": f"Video {i}",
            "file_path": f"/d/{i}.mp4",
            "size_bytes": i,
            "tags": [],
        }
        for i in range(max(sizes))
    ]
    for count in sizes:
        t = time.perf_counter()
        base.save_history(entries[:count])
        save = time.perf_counter() - t
        t = time.perf_counter()
        base.load_history()
        load = time.perf_counter() - t
        t = time.perf_counter()
        base.append_history(entries[0])
        append = time.perf_counter() - t
        print(
            f"{count:6d} rows: save {save * 1000:7.0f} ms  load {load * 1000:6.0f} ms  append {append * 1000:5.1f} ms"
        )


if __name__ == "__main__":
    main([int(a) for a in sys.argv[1:]] or [1000, 5000, base.HISTORY_LIMIT_ROWS])
