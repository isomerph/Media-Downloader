"""Python <-> QML bridge for the "paste links -> analyse each -> pick -> queue" flow.

Every link becomes its own *job* (a row of ``jobs``) that analyses itself in the background (three at a time).
A bad link only fails its own row. Per-download defaults (Save as, quality, container, Save to) apply to new
jobs and to the jobs' queueing, without touching the global settings.
"""
import re
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (Property, QAbstractListModel, QByteArray, QModelIndex, QObject, QTimer, QUrl, Qt, Signal,
                            Slot)

from application import analyze_service as az

ROLE_NAMES = ["jobId", "url", "label", "state", "error", "title", "uploader", "site", "thumbnail", "duration",
              "isPlaylist", "playlistCount", "selectedCount", "qualities", "containers", "hasVideo", "media",
              "quality", "container", "duplicate", "duplicateText", "canOverwrite", "entries", "isSearch", "selector"]
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
MAX_PARALLEL = 3


EMBED_TEXT = {
    "video_webm": "You've chosen WebM as the video container. WebM can't hold an embedded thumbnail.",
    "video_auto_maybe_webm": "Your container is set to Auto. YouTube's higher-quality streams (VP9 / AV1) merge into "
                             ".webm, which can't hold an embedded thumbnail. H.264-only sources are fine.",
    "audio_auto_maybe_webm": "Your audio format is Auto (keep original). Most video sites serve audio in a .webm "
                             "container, which can't hold an embedded thumbnail.",
    "audio_wav": "WAV files can't hold an embedded thumbnail.",
}


def _py(value):
    return value.toVariant() if hasattr(value, "toVariant") else value


def _apply(choice: Dict[str, Any], tweak: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(choice)
    for k, v in (tweak or {}).items():
        if k == "overrides":
            out["overrides"] = {**out.get("overrides", {}), **v}
        elif k == "container" and out.get("media") != "video":
            continue
        else:
            out[k] = v
    return out


def split_input(text: str) -> List[Dict[str, str]]:
    """Pull every link out of pasted text (any separators); leftover words on a line become a search."""
    found: List[Dict[str, str]] = []
    seen = set()
    for line in (text or "").splitlines():
        urls = [u.rstrip(".,;)") for u in URL_RE.findall(line)]
        rest = URL_RE.sub(" ", line).strip(" \t,;")
        for u in urls:
            if u not in seen:
                seen.add(u)
                found.append({"kind": "url", "value": u})
        if rest and not urls:
            if rest.lower().startswith(("http", "www.")) or re.fullmatch(r"[\w.-]+\.[a-z]{2,}(/\S*)?", rest, re.I):
                url = rest if rest.lower().startswith("http") else "https://" + rest
                if url not in seen:
                    seen.add(url)
                    found.append({"kind": "url", "value": url})
            elif rest not in seen:
                seen.add(rest)
                found.append({"kind": "search", "value": rest})
    return found


class JobModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: List[Dict[str, Any]] = []
        self._roles = {Qt.UserRole + 1 + i: n for i, n in enumerate(ROLE_NAMES)}
        self._index = {n: i for i, n in enumerate(ROLE_NAMES)}

    def roleNames(self):  # noqa: N802
        return {k: QByteArray(v.encode()) for k, v in self._roles.items()}

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        name = self._roles.get(role)
        return self.rows[index.row()].get(name) if name else None

    def position(self, job_id: str) -> int:
        return next((i for i, r in enumerate(self.rows) if r["jobId"] == job_id), -1)

    def append(self, row: Dict[str, Any]) -> None:
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows))
        self.rows.append(row)
        self.endInsertRows()

    def update(self, job_id: str, **values) -> None:
        i = self.position(job_id)
        if i >= 0:
            self.rows[i].update(values)
            self.dataChanged.emit(self.index(i), self.index(i))

    def remove(self, job_id: str) -> None:
        i = self.position(job_id)
        if i >= 0:
            self.beginRemoveRows(QModelIndex(), i, i)
            del self.rows[i]
            self.endRemoveRows()

    def clear(self) -> None:
        self.beginResetModel()
        self.rows = []
        self.endResetModel()


def _blank(job_id: str, url: str, label: str, media: str, is_search: bool) -> Dict[str, Any]:
    row = {n: "" for n in ROLE_NAMES}
    row.update(selector="", jobId=job_id, url=url, label=label, state="analyzing", media=media, quality="Best", container="Auto",
               isPlaylist=False, playlistCount=0, selectedCount=0, qualities=[], containers=[], hasVideo=True,
               duplicate=False, canOverwrite=False, entries=[], isSearch=is_search)
    return row


class AnalyzeBridge(QObject):
    changed = Signal()
    message = Signal(str)
    added = Signal(int)                       # number of items queued
    _done = Signal(str, dict)                 # worker thread -> GUI thread (job id, raw result)

    def __init__(self, analyzer: Optional[az.AnalyzeService] = None, queue_service=None, settings_service=None, parent=None):
        super().__init__(parent)
        self._analyzer, self._queue, self._settings = analyzer, queue_service, settings_service
        self.dialogs = None
        self._overrides: Dict[str, Any] = {}
        self._selectors: Dict[str, str] = {}
        self._jobs = JobModel(self)
        self._raw: Dict[str, Dict[str, Any]] = {}
        self._seq = 0
        self._gate = threading.Semaphore(MAX_PARALLEL)
        # per-download defaults for the links on this page (never written to the global settings)
        self._media, self._quality, self._container, self._folder = "video", "Best", "Auto", ""
        self._done.connect(self._on_done, Qt.QueuedConnection)

    # ---- per-download options (overrides of the saved settings; never written back) ----------------------
    @Property("QVariantList", constant=True)
    def overrideSpecs(self):  # noqa: N802
        return self._settings.override_specs() if self._settings else []

    @Property("QVariantMap", notify=changed)
    def overrides(self):
        return dict(self._overrides)

    @Property(int, notify=changed)
    def overrideCount(self) -> int:  # noqa: N802
        return len(self._overrides)

    @Property("QVariantMap", notify=changed)
    def effective(self):
        return self._settings.effective(self._overrides) if self._settings else {}

    @Slot(str, "QVariant")
    def setOverride(self, key: str, value) -> None:  # noqa: N802
        if self._settings is None:
            return
        result = self._settings.validate_override(key, _py(value))
        if not result["ok"]:
            self.message.emit(result["error"])
            return
        if result["value"] == self._settings.values().get(key):
            self._overrides.pop(key, None)       # same as the saved value: not an override
        else:
            self._overrides[key] = result["value"]
        self.changed.emit()

    @Slot(str)
    def resetOverride(self, key: str) -> None:  # noqa: N802
        self._overrides.pop(key, None)
        self.changed.emit()

    @Slot()
    def resetOverrides(self) -> None:  # noqa: N802
        self._overrides.clear()
        self.changed.emit()

    # ---- link info, format explorer, URL tools -------------------------------------------------------------
    @Slot(str, result="QVariantMap")
    def linkInfo(self, job_id: str):  # noqa: N802
        from application.link_inspect import link_info
        raw = self._raw.get(job_id)
        return link_info(self._row(job_id).get("url", ""), raw) if raw else {}

    @Slot(str, result="QVariantList")
    def formatRows(self, job_id: str):  # noqa: N802
        from application.link_inspect import explorer_rows
        raw = self._raw.get(job_id)
        return explorer_rows(raw) if raw else []

    @Slot(str, str)
    def setSelector(self, job_id: str, selector: str) -> None:  # noqa: N802
        """Use one exact format for this link (from the format explorer); empty clears it."""
        if job_id in self._raw:
            self._selectors[job_id] = selector
            self._jobs.update(job_id, selector=selector)
            self.changed.emit()

    @Slot(str, result=str)
    def selectorFor(self, job_id: str) -> str:  # noqa: N802
        return self._selectors.get(job_id, "")

    @Slot(str, result=str)
    def cleanLinks(self, text: str) -> str:  # noqa: N802
        """Normalise, de-duplicate and rule-check a pasted list. Returns the cleaned text (one link per line)."""
        from core import persistence, url_ops
        res = url_ops.clean_url_list(text, persistence.load_url_rules())
        self.message.emit(f"Kept {len(res['kept'])} of {res['total_candidates']} links"
                          + (f" ({res['blocked']} blocked or invalid, {res['removed'] - res['blocked']} duplicates)"
                             if res["removed"] else ""))
        return "\n".join(res["kept"])

    @Slot(str, result=str)
    def readLinksFile(self, file_url: str) -> str:  # noqa: N802
        """Text of a .txt/.csv file of links (a file:// URL or a path); links are picked out when analysed."""
        path = QUrl(file_url).toLocalFile() or file_url
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError as exc:
            self.message.emit(f"Couldn't read that file: {exc.strerror or exc}")
            return ""

    @Slot(str, result="QVariantMap")
    def previewLinks(self, text: str):  # noqa: N802
        """What would be analysed: kept links plus counts, without starting anything."""
        from core import persistence, url_ops
        res = url_ops.clean_url_list(text, persistence.load_url_rules())
        return {"kept": res["kept"], "total": res["total_candidates"], "blocked": res["blocked"], "removed": res["removed"]}

    # ---- thumbnail embedding vs. container (asks once, can remember the answer) ---------------------------
    def _embed_gate(self, media: str, container: str, proceed) -> None:
        """``proceed(tweak)``: tweak is a dict of changes for this batch ({} = none); not called on cancel."""
        if self._settings is None:
            return proceed({})
        from core import download_service as ds
        eff = self._settings.effective(self._overrides)
        action, reason = ds.check_thumbnail_embed_compatibility(
            embed_thumb=bool(eff.get("embed_thumb_in_file")), media_type=media,
            container=container or "Auto", audio_format=str(eff.get("audio_format") or "Auto"),
            saved_choice=str(self._settings.raw("thumbnail_webm_choice", "") or ""))
        if action == "ok":
            return proceed({})
        if action == "use_mkv":
            return proceed(self._tweak("mkv", media))
        if action == "skip_embed":
            return proceed(self._tweak("skip", media))
        if self.dialogs is None:
            return proceed({})
        text = EMBED_TEXT.get(reason, "The chosen format can't hold an embedded thumbnail.")
        mkv = "Switch to MKV and embed" if media == "video" else "Switch to Opus and embed"
        buttons = ["Cancel", "Skip embedding", mkv, "Skip always", "Switch always"]
        def answered(button, _v):
            if button not in buttons[1:]:
                return
            choice = "skip" if "kip" in button else "mkv"
            if button.endswith("always") and self._settings is not None:
                self._settings.set_raw("thumbnail_webm_choice", choice)
            proceed(self._tweak(choice, media))
        self.dialogs.ask("Thumbnail embedding not supported",
                         text + "\n\nSwitching is a lossless remux (no re-encoding). Skipping writes the thumbnail "
                         "next to the file instead.", buttons, answered)

    @staticmethod
    def _tweak(choice: str, media: str) -> Dict[str, Any]:
        if choice == "skip":
            return {"overrides": {"embed_thumb_in_file": False}}
        return {"container": "MKV"} if media == "video" else {"overrides": {"audio_format": "Opus"}}

    # ---- model + counters -----------------------------------------------------------------------------
    @Property(QObject, constant=True)
    def jobs(self): return self._jobs

    def _count(self, state: str) -> int:
        return sum(1 for r in self._jobs.rows if r["state"] == state)

    @Property(int, notify=changed)
    def count(self) -> int: return len(self._jobs.rows)

    @Property(int, notify=changed)
    def analyzingCount(self) -> int: return self._count("analyzing")  # noqa: N802

    @Property(int, notify=changed)
    def readyCount(self) -> int: return self._count("ready")  # noqa: N802

    @Property(bool, notify=changed)
    def busy(self) -> bool: return self._count("analyzing") > 0

    # ---- per-download defaults ------------------------------------------------------------------------
    @Property(str, notify=changed)
    def defaultMedia(self) -> str: return self._media  # noqa: N802

    @Property(str, notify=changed)
    def defaultQuality(self) -> str: return self._quality  # noqa: N802

    @Property(str, notify=changed)
    def defaultContainer(self) -> str: return self._container  # noqa: N802

    @Property(str, notify=changed)
    def saveFolder(self) -> str: return self._folder  # noqa: N802

    @Slot(str)
    def setDefaultMedia(self, media: str) -> None:  # noqa: N802
        if media in ("video", "audio"):
            self._media = media
            self.changed.emit()

    @Slot(str)
    def setDefaultQuality(self, quality: str) -> None:  # noqa: N802
        self._quality = quality or "Best"
        self.changed.emit()

    @Slot(str)
    def setDefaultContainer(self, container: str) -> None:  # noqa: N802
        self._container = container or "Auto"
        self.changed.emit()

    @Slot(str)
    def setSaveFolderUrl(self, url: str) -> None:  # noqa: N802
        """Native folder dialog result (file:// URL or plain path); "" resets to the global default folder."""
        path = QUrl(url).toLocalFile() if url.startswith("file:") else url
        self._folder = path or ""
        self.changed.emit()

    @Property(str, notify=changed)
    def saveFolderLabel(self) -> str:  # noqa: N802
        if self._folder:
            return self._folder
        src = getattr(self._queue, "options_source", None)
        base = getattr(src, "base_folder", None)
        return str(base) if base else "Default download folder"

    # ---- adding links ---------------------------------------------------------------------------------
    @Slot(str, result=int)
    def addLinks(self, text: str) -> int:  # noqa: N802
        """Start analysing every link in ``text``. Returns how many new links were started."""
        if self._analyzer is None:
            self.message.emit("The download engine isn't connected in this preview.")
            return 0
        items = split_input(text)
        if not items:
            return 0
        known = {r["url"] for r in self._jobs.rows}
        started = dupes = 0
        for item in items:
            value = item["value"]
            is_search = item["kind"] == "search"
            target = f"ytsearch10:{value}" if is_search else value
            if target in known:
                dupes += 1
                continue
            known.add(target)
            self._start(target, f"Search: {value}" if is_search else value, is_search)
            started += 1
        if dupes and not started:
            self.message.emit("Already in the list.")
        elif dupes:
            self.message.emit(f"{dupes} link{'s' if dupes != 1 else ''} already in the list.")
        return started

    @Slot(str)
    def analyze(self, url: str) -> None:
        self.addLinks(url)

    def _start(self, target: str, label: str, is_search: bool) -> None:
        self._seq += 1
        job_id = f"j{self._seq}"
        self._jobs.append(_blank(job_id, target, label, self._media, is_search))
        self.changed.emit()
        analyzer = self._analyzer

        def work():
            with self._gate:
                try:
                    raw = analyzer.analyze(target)
                except Exception as exc:  # noqa: BLE001
                    raw = {"valid": False, "error": str(exc) or exc.__class__.__name__}
            self._done.emit(job_id, raw)
        threading.Thread(target=work, daemon=True).start()

    @Slot(str, dict)
    def _on_done(self, job_id: str, raw: dict) -> None:
        if self._jobs.position(job_id) < 0:
            return                                          # dismissed while analysing
        ids, urls = self._known_history()
        summary = az.summarize(raw, ids, urls)
        if not summary.get("valid"):
            self._jobs.update(job_id, state="error", error=summary.get("error") or "This link could not be analysed.")
            self.changed.emit()
            return
        self._raw[job_id] = raw
        has_video = bool(summary.get("hasVideo"))
        media = self._media if (self._media == "audio" or has_video) else "audio"
        avail = {q["value"] for q in summary["qualities"]}
        quality = self._quality if self._quality in avail else "Best"
        self._jobs.update(
            job_id, state="ready", error="", title=summary["title"], uploader=summary["uploader"],
            site=summary["site"], thumbnail=summary["thumbnail"], duration=summary["duration"],
            isPlaylist=summary["isPlaylist"], playlistCount=summary["playlistCount"],
            qualities=summary["qualities"], hasVideo=has_video, media=media, quality=quality,
            entries=summary["entries"], selectedCount=sum(1 for e in summary["entries"] if e["checked"]))
        self._apply_container(job_id, self._container)
        self._refresh_dup(job_id)
        if summary["thumbnail"] and getattr(self._queue, "thumbs", None) is not None:
            self._queue.thumbs.register(raw.get("url") or self._row(job_id)["url"], summary.get("videoId") or None,
                                        summary["thumbnail"])
        self.changed.emit()

    def _known_history(self):
        if self._queue is None:
            return (), ()
        from core.utils import normalize_url
        entries = [e for e in self._queue.history_lookup() if e.get("status") == "Completed"]
        return ([e.get("video_id") for e in entries], [normalize_url(e.get("url", "")) for e in entries])

    # ---- per-job choices ------------------------------------------------------------------------------
    def _row(self, job_id: str) -> Dict[str, Any]:
        i = self._jobs.position(job_id)
        return self._jobs.rows[i] if i >= 0 else {}

    def _apply_container(self, job_id: str, wanted: str) -> None:
        row, raw = self._row(job_id), self._raw.get(job_id)
        if not row or not raw:
            return
        options = az.containers_for(raw, row["quality"])
        avail = {c["value"] for c in options if c["available"]}
        self._jobs.update(job_id, containers=options, container=wanted if wanted in avail else "Auto")

    @Slot(str, str)
    def setMedia(self, job_id: str, media: str) -> None:  # noqa: N802
        if media in ("video", "audio") and self._row(job_id):
            self._jobs.update(job_id, media=media)
            self._refresh_dup(job_id)
            self.changed.emit()

    @Slot(str, str)
    def setQuality(self, job_id: str, quality: str) -> None:  # noqa: N802
        if self._row(job_id):
            self._jobs.update(job_id, quality=quality or "Best")
            self._apply_container(job_id, self._row(job_id)["container"])
            self.changed.emit()

    @Slot(str, str)
    def setContainer(self, job_id: str, container: str) -> None:  # noqa: N802
        if self._row(job_id):
            self._jobs.update(job_id, container=container or "Auto")
            self.changed.emit()

    def _set_entries(self, job_id: str, entries: List[Dict[str, Any]]) -> None:
        self._jobs.update(job_id, entries=entries, selectedCount=sum(1 for e in entries if e["checked"]))
        self.changed.emit()

    @Slot(str, int)
    def toggleEntry(self, job_id: str, pos: int) -> None:  # noqa: N802
        row = self._row(job_id)
        if row and 0 <= pos < len(row["entries"]):
            entries = [dict(e) for e in row["entries"]]
            entries[pos]["checked"] = not entries[pos]["checked"] and not entries[pos]["failed"]
            self._set_entries(job_id, entries)

    @Slot(str, bool)
    def selectAll(self, job_id: str, value: bool) -> None:  # noqa: N802
        row = self._row(job_id)
        if row:
            self._set_entries(job_id, [dict(e, checked=bool(value) and not e["failed"]) for e in row["entries"]])

    @Slot(str, str, int, int)
    def selectRange(self, job_id: str, mode: str, start: int, end: int) -> None:  # noqa: N802
        """mode: range (1-based inclusive start..end) | invert | new (not yet downloaded)."""
        row = self._row(job_id)
        if not row:
            return
        out = []
        for e in row["entries"]:
            n = e["index"] + 1
            if mode == "range":
                checked = start <= n <= end
            elif mode == "invert":
                checked = not e["checked"]
            else:
                checked = not e["downloaded"]
            out.append(dict(e, checked=checked and not e["failed"]))
        self._set_entries(job_id, out)

    # ---- duplicate check + queueing -------------------------------------------------------------------
    def _choice(self, job_id: str, duplicate: str = "download") -> Dict[str, Any]:
        row = self._row(job_id)
        video = row["media"] == "video"
        return {"url": row["url"], "media": row["media"], "quality": row["quality"] if video else None,
                "container": row["container"] if video else None, "duplicate": duplicate,
                "indexes": [e["index"] for e in row["entries"] if e["checked"]], "folder": self._folder,
                "overrides": dict(self._overrides), "selector": self._selectors.get(job_id) or None}

    def _refresh_dup(self, job_id: str) -> None:
        raw = self._raw.get(job_id)
        if self._queue is not None and raw and raw.get("valid") and not raw.get("is_playlist"):
            dup = self._queue.check_duplicate(raw, self._choice(job_id))
        else:
            dup = {"duplicate": False, "reasons": [], "canOverwrite": False}
        self._jobs.update(job_id, duplicate=bool(dup.get("duplicate")), canOverwrite=bool(dup.get("canOverwrite")),
                          duplicateText="\n".join(dup.get("reasons", [])))

    @Slot(str)
    def refreshDuplicate(self, job_id: str) -> None:  # noqa: N802
        self._refresh_dup(job_id)
        self.changed.emit()

    @Slot(str, str, result=bool)
    def confirm(self, job_id: str, duplicate: str = "download") -> bool:
        """Queue one link's choice. ``duplicate``: download | skip | anyway | overwrite."""
        row, raw = self._row(job_id), self._raw.get(job_id)
        if self._queue is None or not row or not raw:
            return False
        if row["isPlaylist"] and not any(e["checked"] for e in row["entries"]):
            self.message.emit("Select at least one item.")
            return False
        done: Dict[str, Any] = {}

        def go(tweak):
            done["r"] = self._finish(job_id, duplicate, _apply(self._choice(job_id, duplicate), tweak))
        if duplicate == "skip":
            go({})
        else:
            self._embed_gate(row["media"], row["container"], go)
        return bool(done.get("r", False))

    def _finish(self, job_id: str, duplicate: str, choice: Dict[str, Any]) -> bool:
        raw = self._raw.get(job_id)
        if raw is None or self._queue is None:
            return False
        result = self._queue.add_analyzed(raw, choice)
        if result["added"]:
            n = result["added"]
            self.message.emit("Added 1 item to the queue" if n == 1 else f"Added {n} items to the queue")
            self.added.emit(n)
            self.dismiss(job_id)
        elif result["error"]:
            self.message.emit(result["error"])
        elif duplicate == "skip":
            self.message.emit("Skipped")
            self.dismiss(job_id)
        return bool(result["added"])

    @Slot(result=int)
    def addAll(self) -> int:  # noqa: N802
        """Queue every ready link that isn't a duplicate (duplicates and empty playlists stay for a decision)."""
        ready = [dict(r) for r in self._jobs.rows if r["state"] == "ready"]
        if not ready:
            return 0
        box: Dict[str, Any] = {}
        self._embed_gate(self._media, self._container, lambda tw: box.update(t=tw))
        if "t" not in box:                       # the question is open; the user presses Add all again after it
            return 0
        return self._add_all(ready, box["t"])

    def _add_all(self, ready, tweak) -> int:
        total = kept = 0
        for row in ready:
            if row["duplicate"] or (row["isPlaylist"] and not any(e["checked"] for e in row["entries"])):
                kept += 1
                continue
            result = self._queue.add_analyzed(self._raw[row["jobId"]], _apply(self._choice(row["jobId"]), tweak)) if self._queue else {"added": 0}
            if result.get("added"):
                total += result["added"]
                self.dismiss(row["jobId"])
            else:
                kept += 1
        if total:
            self.added.emit(total)
        self.message.emit((f"Added {total} item{'s' if total != 1 else ''} to the queue" if total else "Nothing to add")
                          + (f"; {kept} need your attention" if kept and total else ""))
        return total

    @Slot(str)
    def dismiss(self, job_id: str) -> None:
        self._raw.pop(job_id, None)
        self._selectors.pop(job_id, None)
        self._jobs.remove(job_id)
        self.changed.emit()

    @Slot(str)
    def retry(self, job_id: str) -> None:
        row = self._row(job_id)
        if row and row["state"] == "error":
            url, label, is_search = row["url"], row["label"], row["isSearch"]
            self.dismiss(job_id)
            self._start(url, label, is_search)

    @Slot()
    def clearAll(self) -> None:  # noqa: N802
        self._raw.clear()
        self._jobs.clear()
        self.changed.emit()

    @Slot()
    def reset(self) -> None:
        self.clearAll()
