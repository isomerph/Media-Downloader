"""Hooks the download engine up to the saved settings, like the widget window does at start-up.

Everything the classic DownloaderWindow sets on the queue manager lives here: the speed-limit / stall / request-delay /
post-download providers, retry policy, per-domain cap, scheduled start, completion action (sleep / shut down with a
countdown), webhooks, notifications, low-disk warnings, queue-state save + restore after a crash, the clipboard monitor
and the watch folder.
"""
import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QTimer, Property, Signal, Slot

try:
    from core.constants import APP_NAME, WATCH_FOLDER_POLL_MS, WATCH_FOLDER_URL_RE, __version__
except Exception:  # noqa: BLE001
    APP_NAME, WATCH_FOLDER_POLL_MS, __version__, WATCH_FOLDER_URL_RE = "Media Downloader Ultra", 3000, "", None


class EngineBridge(QObject):
    message = Signal(str)
    changed = Signal()
    linksReady = Signal(str)
    pageRequested = Signal(int)
    notificationRequested = Signal(str, str, bool)      # title, text, success (tray balloon when the window is hidden)

    def __init__(self, queue_service=None, settings_service=None, dialogs=None, parent=None):
        super().__init__(parent)
        self.service, self.settings, self.dialogs = queue_service, settings_service, dialogs
        self._paused = False
        self._completion_kind = ""
        self._completion_left = 0
        self._low_disk = ""
        self._last_clip = ""
        self._watch_seen: Dict[str, float] = {}
        self._watch_dead = False
        self._installed = False
        self._last_start = None
        self.crash_timestamp: Optional[float] = None
        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._completion_tick)
        self._clip = QTimer(self)
        self._clip.setInterval(1200)
        self._clip.timeout.connect(self._poll_clipboard)
        self._watch = QTimer(self)
        self._watch.setInterval(WATCH_FOLDER_POLL_MS)
        self._watch.timeout.connect(self._poll_watch_folder)
        self._save = QTimer(self)
        self._save.setInterval(30000)
        self._save.timeout.connect(self.saveState)

    # ---- settings access ---------------------------------------------------------------------------------
    def _s(self, key: str, default: Any = None) -> Any:
        if self.settings is None:
            return default
        return self.settings.settings.get(key, default)

    def _manager(self):
        return self.service.manager if self.service is not None else None

    # ---- install -----------------------------------------------------------------------------------------
    def install(self) -> None:
        m = self._manager()
        if m is None or self._installed:
            return
        self._installed = True
        m.set_post_download_command_provider(lambda: self._s("post_download_command", ""))
        m.set_post_download_rules_provider(lambda: self._s("post_download_rules", []))
        m.set_speed_limit_provider(self._speed_limit)
        m.set_stall_timeout_provider(lambda: self._s("stall_timeout_seconds", 90))
        m.set_request_delay_provider(self._request_delay)
        try:
            from core.media_verify import verification_rules_from_settings
            m.verification_rules_provider = lambda: verification_rules_from_settings(dict(self.settings.settings))
        except Exception:  # noqa: BLE001
            pass
        m.queue_paused_changed.connect(self._on_paused)
        m.queue_complete.connect(self._on_queue_complete)
        m.webhook_event.connect(self._on_webhook)
        m.notify.connect(self._on_notify)
        m.storage_warning.connect(self._on_storage_warning)
        self.refresh()
        try:
            m.restore_schedule_target(self._s("scheduled_start_at", ""))
        except Exception:  # noqa: BLE001
            pass
        self._last_start = str(self._s("scheduled_start", "") or "")
        try:
            from core.persistence import session_crashed_last_time
            self.crash_timestamp = session_crashed_last_time()
        except Exception:  # noqa: BLE001
            self.crash_timestamp = None
        self._save.start()
        self._clip.start()
        self._watch.start()

    def refresh(self) -> None:
        """Re-apply settings that the manager caches (called whenever settings change)."""
        m = self._manager()
        if m is None:
            return
        try:
            m.set_max_concurrent(int(self._s("max_concurrent_downloads", 2) or 2))
            m.set_max_concurrent_per_domain(int(self._s("max_concurrent_per_domain", 2) or 2))
        except Exception:  # noqa: BLE001
            pass
        src = getattr(self.service, "options_source", None)
        if src is not None:
            try:
                m.set_retry_policy(src.panel.retry_policy())
            except Exception:  # noqa: BLE001
                pass
        self._watch_seen.clear()
        self._watch_dead = False
        start = str(self._s("scheduled_start", "") or "")
        if start != self._last_start:
            self._last_start = start
            try:
                m.set_scheduled_start(start)
                if self.settings is not None:
                    self.settings.set_raw("scheduled_start_at", m.get_schedule_target_iso())
            except Exception:  # noqa: BLE001
                pass

    # ---- providers -----------------------------------------------------------------------------------------
    def _speed_limit(self, url: str = ""):
        from core.bandwidth_schedule import current_schedule, per_site_limit
        matched, limit = per_site_limit(url, self._s("per_site_speed_limits", {}))
        if matched:
            return limit
        matched, limit = current_schedule(self._s("bandwidth_schedules", []))
        if matched:
            return limit
        from core.constants import SPEED_LIMIT_MAP
        from core.utils import parse_speed
        choice = str(self._s("speed_limit", "Unlimited"))
        if choice == "Unlimited":
            return None
        if choice == "Custom":
            return parse_speed(str(self._s("custom_speed", "")))
        return SPEED_LIMIT_MAP.get(choice)

    def _request_delay(self, url: str):
        from core.bandwidth_schedule import per_site_request_delay
        try:
            matched, delay = per_site_request_delay(url, self._s("per_site_request_delay_ms", {}))
        except Exception:  # noqa: BLE001
            return None, None
        return (delay, delay) if matched else (None, None)

    # ---- paused queue ----------------------------------------------------------------------------------------
    def _on_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self.changed.emit()

    @Property(bool, notify=changed)
    def queuePaused(self) -> bool:  # noqa: N802
        return self._paused

    @Slot()
    def resumeAll(self) -> None:  # noqa: N802
        if self._manager() is not None:
            self._manager().resume_all()

    # ---- notifications / low disk ------------------------------------------------------------------------------
    def _on_notify(self, title: str, text: str, success: bool) -> None:
        if title == "Storage Warning":
            return                               # shown as an actionable banner instead
        self.message.emit(f"{title}: {text}")
        self.notificationRequested.emit(title, text, bool(success))

    def _on_storage_warning(self, folder: str, free_bytes: int) -> None:
        from core.utils import format_size
        self._low_disk = f"Low disk space ({format_size(free_bytes)} free at {folder})."
        self.changed.emit()
        self.message.emit(self._low_disk)

    @Property(str, notify=changed)
    def lowDiskText(self) -> str:  # noqa: N802
        return self._low_disk

    @Slot()
    def dismissLowDisk(self) -> None:  # noqa: N802
        self._low_disk = ""
        self.changed.emit()

    # ---- completion action (sleep / shut down) ------------------------------------------------------------------
    def _action(self) -> str:
        return str(self._s("completion_action", "none") or "none").lower()

    def _on_queue_complete(self) -> None:
        action = self._action()
        if action not in ("sleep", "shutdown"):
            return
        try:
            delay = int(self._s("completion_action_delay_seconds", 60) or 60)
        except (TypeError, ValueError):
            delay = 60
        self._completion_kind, self._completion_left = action, max(10, delay)
        self._tick.start()
        self.changed.emit()

    def _still_valid(self, action: str) -> bool:
        m = self._manager()
        if self._action() != action or m is None:
            return False
        return not any(i.get("status") in ("Queued", "Downloading", "Verifying") for i in m.queue_items.values())

    def _completion_tick(self) -> None:
        if not self._still_valid(self._completion_kind):
            return self.cancelCompletion(silent=True)
        self._completion_left -= 1
        if self._completion_left <= 0:
            self._tick.stop()
            kind, self._completion_kind = self._completion_kind, ""
            self.changed.emit()
            return self._execute(kind)
        self.changed.emit()

    @Property(str, notify=changed)
    def completionText(self) -> str:  # noqa: N802
        if not self._completion_kind:
            return ""
        verb = "sleeping" if self._completion_kind == "sleep" else "shutting down"
        return f"Queue complete – {verb} in {self._completion_left}s"

    @Slot()
    def cancelCompletion(self, silent: bool = False) -> None:  # noqa: N802
        self._tick.stop()
        self._completion_kind, self._completion_left = "", 0
        self.changed.emit()
        if not silent:
            self.message.emit("Automatic action cancelled.")

    def _execute(self, action: str) -> None:
        import platform
        import subprocess
        if action not in ("sleep", "shutdown") or not self._still_valid(action):
            return
        system = platform.system()
        try:
            if action == "sleep":
                if system == "Windows":
                    subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
                elif system == "Darwin":
                    subprocess.Popen(["pmset", "sleepnow"])
                else:
                    subprocess.Popen(["loginctl", "suspend"])
            else:
                if system == "Windows":
                    subprocess.Popen(["shutdown", "/s", "/t", "0"])
                elif system == "Darwin":
                    subprocess.Popen(["osascript", "-e", 'tell app "System Events" to shut down'])
                else:
                    subprocess.Popen(["loginctl", "poweroff"])
        except (OSError, FileNotFoundError) as exc:
            if self.dialogs is not None:
                self.dialogs.info("Automatic action failed",
                                  f"The queue completed successfully, but the automatic {action} could not be started:\n\n{exc}",
                                  kind="warning")

    # ---- webhooks ----------------------------------------------------------------------------------------------
    def _on_webhook(self, kind: str, title: str, success: bool) -> None:
        url = str(self._s("webhook_url", "") or "").strip()
        if not url.startswith("https://") or kind not in (self._s("webhook_events") or []):
            return
        payload = {"event": kind, "title": title, "success": success, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "app": APP_NAME, "version": __version__}
        proxy = str(self._s("proxy", "") or "")
        import threading
        threading.Thread(target=self._post, args=(url, payload, proxy), daemon=True).start()

    @staticmethod
    def _post(url: str, payload: dict, proxy: str):
        import urllib.error
        import urllib.request
        from core.utils import build_proxy_opener
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": f"{APP_NAME.replace(' ', '-')}/{__version__}"})
            with build_proxy_opener(proxy).open(req, timeout=10) as resp:
                return True, getattr(resp, "status", 200)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return False, str(exc)

    # ---- queue state: save regularly, offer to restore after a restart / crash -----------------------------------
    @Slot()
    def saveState(self) -> None:  # noqa: N802
        m = self._manager()
        if m is not None:
            try:
                m.save_state()
            except Exception:  # noqa: BLE001
                pass

    @Slot()
    def shutdown(self) -> None:
        """Called on quit: save the queue and record a clean exit so the next start skips crash recovery."""
        m = self._manager()
        ok = True
        if m is not None:
            try:
                if self.settings is not None:
                    self.settings.set_raw("scheduled_start_at", m.get_schedule_target_iso())
            except Exception:  # noqa: BLE001
                pass
            try:
                ok = bool(m.save_state())
            except Exception:  # noqa: BLE001
                ok = False
        if ok:
            try:
                from core.persistence import mark_session_clean
                mark_session_clean()
            except Exception:  # noqa: BLE001
                pass

    @Slot()
    def checkSavedState(self) -> None:  # noqa: N802
        """Offer to restore downloads left over from the last session."""
        m = self._manager()
        if m is None:
            return
        from core.queue_manager import QueueManager
        state = QueueManager.load_saved_state()
        if state:
            items = state.get("items", {})
            skipped = state.get("skipped_private", 0)
            skipped = skipped if isinstance(skipped, int) and skipped >= 0 else 0
            if not items:
                if skipped and self.dialogs is not None:
                    self.dialogs.info("Resume previous session",
                                      f"{skipped} private download(s) from the previous session can't be resumed "
                                      "(private items aren't saved to disk). They have been discarded.")
                QueueManager.clear_saved_state()
            elif self.dialogs is not None:
                self.dialogs.ask("Resume previous session",
                                 f"A previous session had {len(items)} download(s) in progress.\n\n"
                                 "Would you like to restore them to the queue?", ["No", "Restore"],
                                 lambda b, _v: self._restore(state) if b == "Restore" else QueueManager.clear_saved_state())
        if self.crash_timestamp is not None:
            self._crash_report()

    def _restore(self, state: dict) -> None:
        from core.queue_manager import QueueManager
        m = self._manager()
        session = self._session_options()
        restored, skipped = m.restore_state(state, on_item_restored=lambda i: m.apply_session_options(i, session))
        QueueManager.clear_saved_state()
        self.message.emit(f"Restored {restored} download(s) from the previous session.")
        if skipped and self.dialogs is not None:
            self.dialogs.info("Resume previous session", f"{skipped} private download(s) can't be resumed and were discarded.")

    def _session_options(self) -> dict:
        options: dict = {}
        proxy = str(self._s("proxy", "") or "")
        if proxy:
            options["proxy"] = proxy
        agent = str(self._s("user_agent", "") or "")
        if agent:
            options.setdefault("http_headers", {})["User-Agent"] = agent
        return options

    def _crash_report(self) -> None:
        import datetime
        ts = self.crash_timestamp
        try:
            when = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts and ts > 0 else ""
        except (OSError, ValueError, OverflowError):
            when = ""
        m = self._manager()
        count = len(m.queue_items) if m is not None else 0
        done = sum(1 for i in (m.queue_items.values() if m is not None else []) if i.get("status") == "Done")
        if self.dialogs is not None:
            self.dialogs.info("The app didn't close properly last time",
                              (f"It ended unexpectedly around {when}.\n\n" if when else "It ended unexpectedly last time.\n\n")
                              + f"{count} download(s) are in the queue now ({done} finished). Partial files are kept so "
                              "downloads resume where they stopped.", kind="warning")
        self.crash_timestamp = None

    # ---- clipboard monitor ---------------------------------------------------------------------------------------
    def _poll_clipboard(self) -> None:
        if not self._s("clipboard_monitor", False):
            return
        from PySide6.QtWidgets import QApplication
        try:
            current = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            return
        if current == self._last_clip:
            return
        self._last_clip = current
        from core import persistence, url_ops
        from core.utils import normalize_url
        rules = persistence.load_url_rules()
        ignored = set(persistence.load_ignored_urls())
        added = []
        for url in url_ops.extract_url_candidates(current.strip()):
            if normalize_url(url) in ignored or not url_ops.url_allowed(url, rules):
                continue
            added.append(url)
        if added:
            self.linksReady.emit("\n".join(added))
            self.message.emit(f"Added from clipboard: {added[0]}" + (f" (+{len(added) - 1} more)" if len(added) > 1 else ""))

    @Slot(bool)
    def resetClipboard(self, _on: bool = True) -> None:  # noqa: N802
        self._last_clip = ""

    # ---- watch folder -------------------------------------------------------------------------------------------
    def _poll_watch_folder(self) -> None:
        if not self._s("watch_folder_enabled", False):
            return
        text = str(self._s("watch_folder_path", "") or "").strip()
        if not text or self._watch_dead:
            return
        folder = Path(text)
        if not folder.is_dir():
            self._watch_dead = True
            self.message.emit(f"Watch folder stopped: {folder} is not a folder.")
            return
        from core import persistence, url_ops
        from core.utils import normalize_url
        try:
            files = list(folder.glob("*.txt")) + list(folder.glob("*.url")) + list(folder.glob("*.list"))
        except OSError:
            return
        rules, ignored = persistence.load_url_rules(), set(persistence.load_ignored_urls())
        for path in files:
            try:
                mtime = path.stat().st_mtime
                if self._watch_seen.get(str(path)) == mtime:
                    continue
                with open(path, "rb") as fh:
                    body = fh.read(1024 * 1024).decode("utf-8", errors="ignore")
            except OSError:
                continue
            self._watch_seen[str(path)] = mtime
            links = [u.rstrip(").,;'\"") for u in WATCH_FOLDER_URL_RE.findall(body)]
            links = [u for u in links if u.startswith("http") and normalize_url(u) not in ignored
                     and url_ops.url_allowed(u, rules)]
            if links:
                self.linksReady.emit("\n".join(links))
                self.message.emit(f"Added {len(links)} link(s) from {path.name}")
