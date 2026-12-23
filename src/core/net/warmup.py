"""Loads the slow-to-load parts in the background at start-up, so the first link you paste is not the one that pays.

yt-dlp brings over a thousand site extractors, and the first check of a link has to load them all and ask each one
whether it claims the address. Doing that while the window is still opening costs nothing the person can see."""

from __future__ import annotations

import threading
import time

from core.system import suppressed

_started = threading.Event()
last_seconds: dict[str, float] = {}


def _step(name: str, fn) -> None:
    began = time.perf_counter()
    try:
        fn()
    except Exception:  # noqa: BLE001 - warming up is an optimisation; any failure just means a slower first use
        suppressed.note()
    last_seconds[name] = time.perf_counter() - began


def run() -> None:
    def yt_dlp_extractors() -> None:
        import yt_dlp
        from yt_dlp.extractor import gen_extractor_classes

        gen_extractor_classes()
        yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}).close()

    def link_routing() -> None:
        from core.net.link_router import classify_url

        classify_url("https://example.org/warmup.mp4")  # asks every extractor once, filling their caches

    def torrents() -> None:
        import libtorrent  # noqa: F401

    for name, fn in (("yt-dlp", yt_dlp_extractors), ("routing", link_routing), ("torrents", torrents)):
        _step(name, fn)


def start() -> bool:
    """Begin warming up on a background thread. True the first time, False when it was already started."""
    if _started.is_set():
        return False
    _started.set()
    threading.Thread(target=run, name="warmup", daemon=True).start()
    return True
