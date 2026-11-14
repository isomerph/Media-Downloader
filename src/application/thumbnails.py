"""Qt-free thumbnail cache shared by the queue and the history.

Analysing a link yields a remote thumbnail URL. ``register`` remembers it (keyed by video id, else by normalised
page URL, persisted in ``index.json``); ``request`` downloads it once into the cache directory in a background
thread and calls ``on_ready``. ``local`` returns the cached file path (or "") so rows can show it instantly, also
for history entries made in earlier sessions.
"""
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Callable, Dict, Optional

MAX_BYTES = 4 * 1024 * 1024
_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}


def default_directory() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "MediaDownloaderUltra" / "thumbs"


def _fetch(url: str):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - http(s) only, checked by caller
        data = resp.read(MAX_BYTES + 1)
        return data, resp.headers.get("Content-Type", "")


class ThumbnailStore:
    def __init__(self, directory: Optional[Path] = None, fetch: Callable = _fetch,
                 on_ready: Optional[Callable[[str], None]] = None):
        self.directory = Path(directory) if directory else default_directory()
        self._fetch, self.on_ready = fetch, on_ready
        self._lock = threading.Lock()
        self._pending = set()
        self._index: Dict[str, Dict[str, str]] = {}
        try:
            self._index = json.loads((self.directory / "index.json").read_text("utf-8"))
        except (OSError, ValueError):
            self._index = {}

    @staticmethod
    def key(url: str = "", video_id: Optional[str] = None) -> str:
        if video_id:
            return "id:" + str(video_id)
        try:
            from core.utils import normalize_url
            url = normalize_url(url or "")
        except Exception:  # noqa: BLE001
            pass
        return "url:" + (url or "")

    def _save(self) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = self.directory / "index.json.tmp"
            tmp.write_text(json.dumps(self._index), "utf-8")
            os.replace(tmp, self.directory / "index.json")
        except OSError:
            pass

    def register(self, url: str, video_id: Optional[str], remote: str) -> None:
        if not remote or not remote.startswith(("http://", "https://")):
            return
        with self._lock:
            for k in {self.key(url, video_id), self.key(url, None)}:
                if k != "url:" and self._index.get(k, {}).get("remote") != remote:
                    self._index[k] = {"remote": remote, "file": ""}
            self._save()
        self.request(url, video_id)

    def local(self, url: str = "", video_id: Optional[str] = None) -> str:
        for k in (self.key(url, video_id), self.key(url, None)):
            f = self._index.get(k, {}).get("file")
            if f and os.path.isfile(f):
                return f
        return ""

    def request(self, url: str, video_id: Optional[str] = None) -> None:
        k = self.key(url, video_id)
        entry = self._index.get(k) or self._index.get(self.key(url, None))
        if not entry or not entry.get("remote") or self.local(url, video_id) or k in self._pending:
            return
        self._pending.add(k)
        remote = entry["remote"]

        def work():
            path = ""
            try:
                data, ctype = self._fetch(remote)
                if data and len(data) <= MAX_BYTES:
                    ext = _EXT.get(ctype.split(";")[0].strip().lower()) or Path(remote.split("?")[0]).suffix or ".jpg"
                    self.directory.mkdir(parents=True, exist_ok=True)
                    target = self.directory / (hashlib.sha1(remote.encode()).hexdigest()[:16] + ext)
                    target.write_bytes(data)
                    path = str(target)
            except Exception:  # noqa: BLE001 - thumbnails are a nicety
                path = ""
            with self._lock:
                self._pending.discard(k)
                if path:
                    for kk in {k, self.key(url, None)}:
                        if kk in self._index:
                            self._index[kk]["file"] = path
                    self._save()
            if path and self.on_ready:
                self.on_ready(k)
        threading.Thread(target=work, daemon=True).start()
