"""Shared test fixtures.

Consolidates the scaffolding that used to be redefined in nearly every
UI test file:

  * ``_Quiet``                  - DownloaderWindow with no network,
                                   no tray, no startup checks.
  * ``get_shared_window()``     - lazily builds and caches the one
                                   shared instance so the multi-second
                                   startup cost is paid once.
  * ``destroy_shared_window()`` - flushes deferred deletes and closes.
  * ``_QuietWindowTest``        - the base class: patches QMessageBox
                                   and settings persistence, exposes
                                   ``self.window``, resets state.
  * ``reset_window_state()``    - the single source of truth for the
                                   "known-empty baseline" every test
                                   needs.
  * ``FakePopen`` / ``FakeProcess`` / ``FakeClock`` / ``FakeOpener`` /
    ``FakeResponse`` / ``FakeFfmpeg`` / ``FakePipe``
                                 - tiny subprocess/HTTP fakes, one copy
                                   each instead of one per file.

Usage:

    import _qt_test_setup      # FIRST
    from _fixtures import _QuietWindowTest, FakePopen

    class MyTests(_QuietWindowTest):
        def test_something(self):
            self.window.url_text.setPlainText(...)
            ...

Files that only need a fake (no window) import just the fake:

    from _fixtures import FakePopen
"""

from __future__ import annotations

import io
import os
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import _qt_test_setup  # noqa: F401 - install finders/paths first

from PySide6.QtWidgets import QApplication, QMessageBox


# =====================================================================
# The shared DownloaderWindow
# =====================================================================

_shared_window = None
_shared_patchers = None


def _build_quiet_window_class():
    """Defer importing main until the test actually needs a window."""
    import main as _main_module

    class _Quiet(_main_module.DownloaderWindow):
        """No-network / no-modal / no-tray subclass.

        Stubs the methods that would otherwise touch the network, the
        tray, or a blocking dialog on startup. Everything else is the
        real DownloaderWindow - the point of the fixture is to exercise
        the real code, not a mock.
        """
        def _startup_dependency_check(self): pass
        def _check_saved_queue_state(self): pass
        def _maybe_auto_check_ytdlp_update(self): pass
        def _maybe_auto_check_app_update(self): pass
        def _setup_tray(self): pass

    return _Quiet


def get_shared_window():
    """Lazily build (and cache) the one shared DownloaderWindow.

    The first call patches QMessageBox, settings persistence, and backup
    - the same set every legacy test file applied by hand. Subsequent
    calls return the cached instance.
    """
    global _shared_window, _shared_patchers
    if _shared_window is not None:
        return _shared_window

    QApplication.instance() or QApplication([])

    _shared_patchers = [
        patch("history_widget.save_history", return_value=True),
        patch("main.load_settings", return_value={}),
        patch("main.save_settings", return_value=True),
        patch("main.backup_config", return_value=None),
        patch("queue_manager.save_queue_state", return_value=True),
        patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok),
        patch.object(QMessageBox, "critical", return_value=QMessageBox.Ok),
        patch.object(QMessageBox, "information", return_value=QMessageBox.Ok),
        patch.object(QMessageBox, "exec", return_value=QMessageBox.Ok),
    ]
    for p in _shared_patchers:
        p.start()

    _Quiet = _build_quiet_window_class()
    _shared_window = _Quiet()
    return _shared_window


def destroy_shared_window():
    """Tear the shared window down. Safe to call multiple times."""
    global _shared_window, _shared_patchers
    if _shared_window is not None:
        _shared_window._force_exit = True
        for name in (
            "_scan_timer", "_clipboard_timer", "_watch_folder_timer",
            "_theme_sync_timer", "_autosave_timer",
        ):
            timer = getattr(_shared_window, name, None)
            if timer is not None:
                timer.stop()
        qm = getattr(_shared_window, "queue_manager", None)
        if qm is not None:
            for name in ("_schedule_timer", "_wake_timer", "_stall_timer"):
                timer = getattr(qm, name, None)
                if timer is not None:
                    timer.stop()
            for timer in list(qm._retry_timers.values()):
                timer.stop()
            qm._retry_timers.clear()
        if hasattr(_shared_window, "_toasts"):
            _shared_window._toasts.dismiss_all()
        _shared_window.close()
        _shared_window.deleteLater()
        QApplication.processEvents()
        _shared_window = None
    for p in (_shared_patchers or []):
        p.stop()
    _shared_patchers = None

    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


# =====================================================================
# The base test class
# =====================================================================

class _QuietWindowTest(unittest.TestCase):
    """Base class for tests that need a live DownloaderWindow.

    Subclasses inherit:

      * ``self.window`` - the shared, resettable window instance.
      * ``self.app``    - the QApplication singleton.
      * Every test starts from a known-empty state (queue cleared,
        URL box cleared, timers stopped, theme reset to light, etc.).

    Does NOT inherit:

      * The shared-instance lifecycle (that belongs to module-level
        setUpModule/tearDownModule so the window is built once per
        module). Subclasses are expected to import this class and let
        the module handle the lifecycle - see any ``test_main_window``
        subclass for the pattern.
    """

    app = None

    def setUp(self):
        from ui_kit import set_theme
        set_theme("light")
        self.window = get_shared_window()
        reset_window_state(self.window)

    def tearDown(self):
        # setUp of the next test resets everything before it runs;
        # tearDown would be a redundant second pass.
        pass


def reset_window_state(w):
    """Bring the shared window back to a known-empty baseline.

    Called before every test. Covers queue items, URL box contents,
    link cards, theme, toasts, banners, clipboard-monitor flag,
    scheduled-start text, metered-hold flag, active-download defaults,
    history, and the per-batch flags.
    """
    # Remove instance-level shadows of methods a prior test installed.
    for attr in ("enqueue", "_duplicate_action", "_exit_application"):
        holder = w.queue_manager if attr == "enqueue" else w
        if attr in holder.__dict__:
            try:
                del holder.__dict__[attr]
            except (AttributeError, KeyError):
                pass

    # Queue.
    qm = w.queue_manager
    for timer in list(qm._retry_timers.values()):
        timer.stop()
    qm._retry_timers.clear()
    qm.active_by_domain.clear()
    qm.active_count = 0
    qm.queue_items.clear()
    qm.pending_ids.clear()
    qm.cancel_events.clear()
    qm.pause_flags.clear()
    qm._verification_aborts.clear()
    qm._reserved_titles.clear()
    qm._groups._groups.clear()
    qm._queue_had_work = False
    qm._schedule_blocked = False
    qm.queue_paused = False
    qm.metered_hold = False
    qm.scheduled_start = ""
    qm._schedule_target = None
    qm._schedule_weekdays = None
    qm._schedule_time = None
    qm.max_concurrent = 2
    qm.max_concurrent_per_domain = 2

    # History.
    hw = getattr(w, "history_widget", None)
    if hw is not None:
        if hasattr(hw, "_save_timer") and hw._save_timer.isActive():
            hw._save_timer.stop()
        hw.history.clear()
        hw._selected_entry_id = None
        hw._refresh()

    # Download page.
    w.url_text.clear()
    for url in list(w.video_tabs.keys()):
        w._remove_video_tab(url)
    w._selected_url = None
    w._failed_check_urls.clear()
    w._url_cache.clear()
    w._thumbnail_pending.clear()
    w._pending_playlist_choices.clear()
    w._pending_history_settings.clear()
    w._checking_count = 0
    w._skip_embed_this_batch = False
    w._bulk_duplicate_choice = None

    # Schedule field mirrors.
    if hasattr(w.queue_widget, "scheduled_start_edit"):
        w.queue_widget.scheduled_start_edit.setText("")
    if hasattr(w, "settings_schedule_edit"):
        w.settings_schedule_edit.setText("")

    # Transient UI.
    if hasattr(w, "_toasts"):
        w._toasts.dismiss_all()
    for banner_id in list(w._banners):
        w._remove_banner(banner_id)

    # Clipboard / watch folder / private mode.
    w.clipboard_monitor_check.setChecked(False)
    w.watch_folder_check.setChecked(False)
    w.watch_folder_edit.clear()
    w.private_mode_check.setChecked(False)
    w._last_seen_clipboard = ""
    w._watch_folder_seen.clear()

    w._force_exit = False

    # Font scale.
    if w.font_scale_combo.currentData() != 100:
        idx = w.font_scale_combo.findData(100)
        if idx >= 0:
            w.font_scale_combo.setCurrentIndex(idx)
        w.settings["ui_font_scale"] = 100

    if hasattr(w, "_refresh_nav_badge"):
        w._refresh_nav_badge()

    w._show_page("download")


# =====================================================================
# Subprocess / HTTP fakes
# =====================================================================

class FakePopen:
    """Stand-in for ``subprocess.Popen``.

    Returns ``stdout``/``stderr`` on the first ``communicate()`` call,
    then raises ``TimeoutExpired`` on subsequent calls - the same shape
    a real poll loop sees when a subprocess finishes between two polls.
    """

    def __init__(self, returncode: int = 0, stdout: str = "",
                 stderr: str = ""):
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self._communicate_calls = 0
        self.terminated = False

    def communicate(self, timeout=None):
        self._communicate_calls += 1
        if self._communicate_calls == 1:
            return self._stdout, self._stderr
        import subprocess as _sp
        raise _sp.TimeoutExpired(cmd="ffmpeg", timeout=timeout or 0.25)

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True


class FakePipe:
    """Minimal readline-able pipe used by FakeProcess."""

    def __init__(self, lines):
        self._lines = list(lines)

    def readline(self):
        if not self._lines:
            return b""
        return self._lines.pop(0)

    def close(self):
        pass


class FakeProcess:
    """Stand-in for a ``subprocess.Popen`` whose stdout is byte-line
    orientable (used by the aria2 progress tests)."""

    def __init__(self, stdout: bytes, stderr: bytes = b""):
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self.terminated = False

    def wait(self):
        return -1 if self.terminated else 0

    def terminate(self):
        self.terminated = True


class FakeFfmpeg:
    """Minimal Popen stand-in used by audio_processing runner tests."""

    def __init__(self, returncode=0, stdout_lines=None, stderr_lines=None):
        self.returncode = returncode
        self.stdout = FakePipe(stdout_lines or [])
        self.stderr = FakePipe(stderr_lines or [])
        self._terminated = False

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self._terminated = True

    def kill(self):
        self._terminated = True


class FakeClock:
    """Stand-in for the ``datetime`` class in queue_manager so tests
    can pin "now" to a fixed instant. Only ``now()`` and
    ``fromisoformat()`` differ; everything else falls through to the
    real ``datetime`` via inheritance.
    """

    _now = datetime(2026, 1, 1, 9, 0, 0)

    @classmethod
    def now(cls, tz=None):
        return cls._now

    @classmethod
    def fromisoformat(cls, text):
        return datetime.fromisoformat(text)


class FakeResponse:
    """Minimal urllib response - supports read(), __enter__, __exit__,
    headers, and status. Used by update-checker tests."""

    def __init__(self, data: bytes, status: int = 200):
        self._data = data
        self._pos = 0
        self.status = status
        self.headers = {"Content-Length": str(len(data))}

    def read(self, n: int = -1):
        if n < 0:
            out = self._data[self._pos:]
            self._pos = len(self._data)
            return out
        end = min(self._pos + n, len(self._data))
        chunk = self._data[self._pos:end]
        self._pos = end
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Minimal OpenerDirector stand-in. Pass ``payload`` (bytes) or
    ``raises`` (exception instance) to control open()."""

    def __init__(self, payload: bytes = b"", raises: BaseException | None = None):
        self._payload = payload
        self._raises = raises
        self.calls = []

    def open(self, request, timeout=None):
        self.calls.append((request, timeout))
        if self._raises is not None:
            raise self._raises
        return FakeResponse(self._payload)


# =====================================================================
# Convenience for module-level setup/teardown
# =====================================================================

def setUpModule():
    """Call from every test module that uses _QuietWindowTest.

    That's a one-liner:

        def setUpModule():
            global app
            app = QApplication.instance() or QApplication([])
            get_shared_window()
    """
    get_shared_window()


def tearDownModule():
    destroy_shared_window()


__all__ = [
    "_QuietWindowTest",
    "get_shared_window",
    "destroy_shared_window",
    "reset_window_state",
    "FakePopen",
    "FakePipe",
    "FakeProcess",
    "FakeFfmpeg",
    "FakeClock",
    "FakeResponse",
    "FakeOpener",
    "setUpModule",
    "tearDownModule",
]
# =====================================================================
# Process-lifetime cleanup
# =====================================================================
#
# The merged test files share ONE DownloaderWindow across the whole
# process. Building it is multi-second on Windows; tearing it down
# between modules would pay that cost 5 more times. Registering the
# teardown at interpreter exit means it happens once.
#
# If a test needs a clean window RIGHT NOW, it can call
# reset_window_state(w) explicitly - that's what _QuietWindowTest.setUp
# already does before every test.

import atexit as _atexit
_atexit.register(destroy_shared_window)