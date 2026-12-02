"""Main-window behaviour that does not need to live next to the window shell.

Holds the update checker and `DownloaderWindowParts`, a mixin with the queue, clipboard, watch-folder,
webhook, theme, link-check, download-option and playlist methods of `DownloaderWindow` (see main.py).
Mixing them in keeps every method's `self` the same window object, so nothing had to be rewritten."""

import kit as theme
import kit as ui_kit
import time
import uuid
import math
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)
from datetime import datetime
from dialogs import (
    BandwidthScheduleDialog,
    format_summary_text,
    FormatDialog,
    show_shortcuts_dialog,
)
from lists import LinkCard
from panels import PlaylistPicker, RawOptionsDialog, VideoTabWidget
from pathlib import Path
from tools import AppearanceDialog, run_in_background
from typing import Callable, Optional
from core import media as raw_options, media as format_choice, utils as command_search
from core.base import (
    __version__,
    _scrub_download_settings,
    APP_NAME,
    APP_UPDATE_CHANNELS,
    APP_UPDATE_CHECK_INTERVAL_SECONDS,
    load_download_profiles,
    load_ignored_urls,
    load_url_rules,
    MAX_PLAYLIST_ENTRIES_TO_QUEUE,
    normalize_quality_preset,
    QUALITY_PRESET_MAP,
    QUALITY_PRESETS,
    save_download_profiles,
    tr,
    URL_CACHE_TTL_SECONDS,
    URL_SCAN_DEBOUNCE_MS,
    WATCH_FOLDER_POLL_MS,
    WATCH_FOLDER_URL_RE,
)
from core.metalink import MetalinkError, is_metalink_url
from core.queue_manager import DownloadJob, build_direct_job, build_metalink_jobs, site_folder
from core.utils import (
    app_update_repo_configured,
    categorize_error,
    check_folder_writable,
    check_link_auto,
    checksums_from_text,
    estimate_playlist_total_size,
    format_size,
    normalize_url,
    resolve_entry_url,
    resolve_outtmpl_for_entry,
    resolve_playlist_folder,
    site_support_hint,
    validate_url,
)


# ============================================================================
# update_checker - yt-dlp and app self-update checks
# ============================================================================

def _ascii_digits(value) -> bool:
    """True for plain 0-9 text (str.isdigit() also accepts characters like "\u00b2" that int() rejects)."""
    text = str(value)
    return text.isascii() and text.isdigit()


class UpdateCheckMixin:
    def _build_update_actions(self) -> None:
        """Phase 2: construct every update-related QAction and keep them
        on self.

        Split out of _build_update_menu so a future Settings page (Phase
        5) can add the *same* QAction objects to a different container
        without rebuilding them. Must be called once from
        DownloaderWindow.__init__ *before* _build_menu, otherwise
        _build_update_menu has nothing to add."""
        self._check_ytdlp_action = QAction(
            tr("Check for yt-dlp Update...", "MenuBar"), self,
            triggered=lambda: self._check_ytdlp_update(silent=False),
        )
        self._auto_update_action = QAction(
            tr("Auto-check for yt-dlp updates daily", "MenuBar"), self, checkable=True,
        )
        self._auto_update_action.setChecked(
            self.settings.get("auto_check_ytdlp_updates", True)
        )
        self._auto_update_action.toggled.connect(self._on_auto_update_toggled)

        self._check_app_update_action = QAction(
            f"Check for {APP_NAME} Update...", self,
            triggered=lambda: self._check_app_update(silent=False),
        )
        self._auto_app_update_action = QAction(
            f"Auto-check for {APP_NAME} updates daily", self, checkable=True,
        )
        self._auto_app_update_action.setChecked(
            self.settings.get("auto_check_app_updates", True)
        )
        self._auto_app_update_action.toggled.connect(self._on_auto_app_update_toggled)

        self._restore_version_action = QAction(
            tr("Go back to the previous version...", "MenuBar"), self,
            triggered=self._restore_previous_version,
        )
        self._app_update_channel_group = QActionGroup(self)
        self._app_update_channel_group.setExclusive(True)
        self._app_update_channel_actions = {}
        for channel in APP_UPDATE_CHANNELS:
            action = QAction(channel, self, checkable=True)
            action.setChecked(
                self.settings.get("app_update_channel", "Stable") == channel
            )
            action.triggered.connect(
                lambda _checked, c=channel: self._on_app_update_channel_changed(c)
            )
            self._app_update_channel_group.addAction(action)
            self._app_update_channel_actions[channel] = action

    def _build_update_menu(self, help_menu) -> None:
        """Populate Help with the pre-built update actions. Called from
        DownloaderWindow._build_menu(), which runs *after*
        _build_update_actions()."""
        help_menu.addAction(self._check_ytdlp_action)
        help_menu.addAction(self._auto_update_action)
        help_menu.addSeparator()
        help_menu.addAction(self._check_app_update_action)
        help_menu.addAction(self._auto_app_update_action)
        help_menu.addAction(self._restore_version_action)
        channel_menu = help_menu.addMenu("Update Channel")
        for action in self._app_update_channel_actions.values():
            channel_menu.addAction(action)

    # ------------------------------------------------------------------
    # yt-dlp self-update
    # ------------------------------------------------------------------

    def _on_auto_update_toggled(self, checked: bool) -> None:
        self.settings["auto_check_ytdlp_updates"] = checked

    def _maybe_auto_check_ytdlp_update(self) -> None:
        if not self._auto_update_action.isChecked():
            return
        last = self.settings.get("last_ytdlp_update_check", "")
        try:
            last_dt = datetime.fromisoformat(last) if last else None
        except ValueError:
            last_dt = None
        if last_dt is not None and last_dt.tzinfo is not None:
            # An offset-bearing stamp (hand-edited or imported) cannot be
            # subtracted from the naive datetime.now(); use local time.
            last_dt = last_dt.astimezone().replace(tzinfo=None)
        if last_dt and (datetime.now() - last_dt).total_seconds() < 86400:
            return
        # Do NOT write last_ytdlp_update_check here. It used to be
        # written before the network call, so a failure - offline
        # machine, proxy down, PyPI returning a 5xx, anything that
        # raised before the version was parsed - still marked the
        # check as "done for today" and the next retry didn't fire
        # for 24 hours. The user's only signal was the log line from
        # on_error, and the next day's check would silently skip
        # because the timestamp said it had already run.
        #
        # The write now happens in _record_ytdlp_check_timestamp,
        # which is passed as on_success and only fires from
        # _check_ytdlp_update's on_done handler - i.e. only after the
        # network call actually returned a version string.
        self._check_ytdlp_update(
            silent=True,
            on_success=self._record_ytdlp_check_timestamp,
        )

    def _record_ytdlp_check_timestamp(self) -> None:
        """Stamp the yt-dlp auto-check as having succeeded, so
        _maybe_auto_check_ytdlp_update's 24-hour gate starts from a
        real check rather than an attempted one. Called from
        _check_ytdlp_update's on_done handler via the on_success
        callback; not called on the manual menu path, so a manual
        "Check now" doesn't reset the daily cadence."""
        self.settings["last_ytdlp_update_check"] = datetime.now().isoformat()

    def _check_ytdlp_update(self, silent: bool = False, on_success=None) -> None:
        """Query PyPI for the latest yt-dlp version.

        `on_success`, when supplied, is called from the completion
        handler after the network call returned a version - it is the
        signal that the check *ran*, not that an update was found.
        _maybe_auto_check_ytdlp_update uses it to write
        last_ytdlp_update_check, so the 24-hour gate measures time
        since a real check rather than time since an attempted one."""
        import yt_dlp
        current = getattr(yt_dlp.version, "__version__", "unknown")

        def worker():
            import json
            from core.utils import build_proxy_opener
            opener = build_proxy_opener(self.options_panel.proxy())
            with opener.open("https://pypi.org/pypi/yt-dlp/json", timeout=8) as resp:
                return json.load(resp).get("info", {}).get("version")

        def on_done(latest):
            # Fire on_success first: _show_update_result pops a dialog
            # on the non-silent path, and a failure inside that (a
            # dialog handler raising, or anything downstream) must not
            # prevent the timestamp from being written - the check
            # itself completed, which is what the timestamp records.
            # Wrapped in its own try/except so a bug in the callback
            # can't take the whole completion handler down with it.
            if on_success is not None:
                try:
                    on_success()
                except Exception as e:  # noqa: BLE001
                    self.log(f"yt-dlp update check: on_success callback failed: {e}")
            self._show_update_result(current, latest, silent)

        def on_error(err):
            # Log the failure regardless of "silent" - a network error on
            # an auto-check used to be completely invisible (no dialog,
            # no log line), so a user whose daily check was quietly
            # failing had no way to find out. (M4)
            self.log(f"yt-dlp update check failed: {err}")
            if not silent:
                QMessageBox.critical(
                    self, tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=err),
                )

        run_in_background(worker, on_done=on_done, on_error=on_error)

    def _show_update_result(self, current: str, latest, silent: bool = False) -> None:
        from core.utils import parse_version

        if not latest:
            if not silent:
                QMessageBox.information(self, tr("Update Check", "MainWindow"), tr("Couldn't determine the latest version.", "MainWindow"))
            return

        # Numeric comparison, not string equality (M4). PyPI returns
        # normalised versions like "2026.8.19" (no leading zero on the
        # month) while a locally installed build can read as
        # "2026.08.19"; string equality treats them as different and
        # nags forever. parse_version strips "v", splits on dots, and
        # int()s each chunk, so padded and unpadded calendar versions
        # compare equal - and a genuinely newer version still sorts
        # greater, so a downgrade can never be offered.
        if parse_version(latest) <= parse_version(current):
            if not silent:
                QMessageBox.information(
                    self, tr("Update Check", "MainWindow"),
                    tr("yt-dlp is up to date ({version}).", "MainWindow").format(version=current),
                )
            return

        self.log(f"yt-dlp {latest} is available (you have {current}).")
        if silent:
            self._show_notification(
                tr("yt-dlp Update Available", "MainWindow"),
                tr("Version {latest} is available.", "MainWindow").format(latest=latest),
                True,
            )
            return
        reply = QMessageBox.question(
            self, tr("Update Available", "MainWindow"),
            tr("yt-dlp {latest} is available (you have {current}).\n\nUpdate now?", "MainWindow").format(latest=latest, current=current)
        )
        if reply == QMessageBox.Yes:
            self._run_ytdlp_update()

    def _run_ytdlp_update(self) -> None:
        """Update yt-dlp, adapting to how the app was packaged.

        Two very different environments produce two different correct
        behaviours:

        * **Running from source (dev or user install).** `sys.executable`
          is a real Python interpreter, and the yt-dlp that the app uses
          was pip-installed into that interpreter's environment. The
          correct update path is `python -m pip install -U yt-dlp` —
          exactly what the original implementation did.

        * **Running as a PyInstaller-frozen build.** `sys.executable` is
          the app's own .exe, not a Python interpreter. `python -m pip`
          has no meaning there; it would just re-launch the app with pip's
          arguments and fail. yt-dlp in a frozen build is bundled *into*
          the app (imported as a Python module), so it can't be replaced
          in place — the whole app needs to be reinstalled to change the
          bundled yt-dlp.

          *If* the packager also dropped a standalone `yt-dlp[.exe]` into
          the bundle's `bin/` directory (matching where ffmpeg and aria2c
          already live), that binary *can* update itself via `yt-dlp -U`,
          which is what this branch uses when it finds one. Otherwise the
          user gets a clear message pointing at the app's release page.

        Before this method handled the frozen case, it fell through to
        the pip branch and produced a cryptic "Update failed." dialog
        with no explanation — the source of the frozen-build yt-dlp
        update issue this method now handles."""
        import sys as _sys
        import subprocess
        from core.utils import find_bundled_ytdlp

        if getattr(_sys, "frozen", False):
            bundled = find_bundled_ytdlp()
            if bundled is None:
                QMessageBox.information(
                    self, tr("Update", "MainWindow"),
                    tr(
                        "yt-dlp is bundled into this packaged build, so it "
                        "can't be updated on its own.\n\n"
                        "Download the latest release of {app} to get the "
                        "newest yt-dlp.", "MainWindow",
                    ).format(app=APP_NAME),
                )
                return

            def worker():
                # yt-dlp's own -U flag: downloads the current release
                # binary and atomically replaces itself. Requires the
                # binary to be the standalone build (which is what a
                # packager would drop into bin/) — a pip-installed
                # console script would not support this.
                from core.utils import _subprocess_creation_flags
                try:
                    result = subprocess.run(
                        [bundled, "-U"],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=180,
                        **_subprocess_creation_flags(),
                    )
                except (OSError, subprocess.TimeoutExpired) as e:
                    return False, str(e)
                output = (result.stdout or "") + (result.stderr or "")
                return result.returncode == 0, output

            def on_done(result):
                ok, output = result
                if ok:
                    QMessageBox.information(
                        self, tr("Update", "MainWindow"),
                        tr("yt-dlp updated. Restart the app to use the new version.", "MainWindow"),
                    )
                else:
                    tail = output.strip()[-800:] or "(no output)"
                    QMessageBox.critical(
                        self, tr("Update Failed", "MainWindow"),
                        tr("Couldn't update yt-dlp:\n\n{output}", "MainWindow").format(output=tail),
                    )

            def on_error(err):
                # worker() catches OSError and TimeoutExpired itself and
                # returns (False, message), so those land in on_done
                # above. Anything that escapes worker() - an unexpected
                # subprocess.SubprocessError, a RuntimeError from a
                # future edit, a bug in the code path that resolves the
                # bundled binary - would otherwise be swallowed by
                # FunctionRunnable and produce no dialog and no log
                # line, i.e. exactly the "Update failed." with no
                # explanation the frozen-build path was written to
                # avoid.
                self.log(f"yt-dlp update failed unexpectedly: {err}")
                QMessageBox.critical(
                    self, tr("Update Failed", "MainWindow"),
                    tr("Couldn't update yt-dlp:\n\n{error}", "MainWindow").format(error=err),
                )

            run_in_background(worker, on_done=on_done, on_error=on_error)
            return

        # Not frozen: the original pip path. M5 changed what we do with
        # the result: previously worker() returned a bare bool and threw
        # stderr away, so on PEP 668 "externally-managed-environment"
        # failures or a dead network the user saw "Update failed." with
        # no explanation and no way forward. Now:
        #
        #   * --disable-pip-version-check stops pip wasting a network
        #     round-trip on the "A new release of pip is available"
        #     check on every update attempt.
        #   * worker() returns (ok, stderr_tail) so on_done has the
        #     actual error text to show.
        #   * on_done recognises the externally-managed case and tells
        #     the user to use a venv or pipx - the correct fix on
        #     Debian 12 / Ubuntu 24.04 / Homebrew Python.
        #   * The displayed stderr is capped at 600 chars to keep the
        #     dialog readable; the full log line goes to the developer
        #     console via self.log().
        def worker():
            from core.utils import update_ytdlp_with_rollback
            try:
                import yt_dlp as _yt
                previous = getattr(_yt.version, "__version__", "")
            except Exception:  # noqa: BLE001
                previous = ""
            return update_ytdlp_with_rollback(_sys.executable, previous)

        def on_done(payload):
            ok, stderr_tail = payload
            if ok:
                # Re-compare versions so a no-op "already up to date"
                # install doesn't claim the app restarted onto a
                # version it was already on.
                try:
                    import importlib
                    import yt_dlp as _ytdlp
                    importlib.reload(_ytdlp)
                    current = getattr(
                        getattr(_ytdlp, "version", None), "__version__", None,
                    )
                except Exception:  # noqa: BLE001
                    current = None
                if current:
                    self.log(f"yt-dlp updated to {current}.")
                QMessageBox.information(
                    self, tr("Update", "MainWindow"),
                    tr(
                        "yt-dlp updated{to}. Restart the app to use the "
                        "new version.", "MainWindow",
                    ).format(
                        to=f" to {current}" if current else "",
                    ),
                )
                return

            # Failure: try to name the cause from the stderr tail.
            tail = stderr_tail or "(no stderr captured)"
            self.log(f"yt-dlp update failed. pip stderr (tail):\n{tail}")
            if tail.startswith("The new yt-dlp"):
                reason, tail = tail, "-"
            elif "externally-managed-environment" in tail.lower():
                reason = tr(
                    "This Python installation is externally managed (PEP "
                    "668), so pip refuses to install packages into it. "
                    "Install yt-dlp inside a virtual environment (python "
                    "-m venv), or use pipx to manage it, then re-run this "
                    "check.", "MainWindow",
                )
            elif "no matching distribution" in tail.lower():
                reason = tr(
                    "PyPI doesn't have a yt-dlp release that matches this "
                    "Python version, or the network is offline.", "MainWindow",
                )
            elif "could not find a version" in tail.lower():
                reason = tr(
                    "PyPI couldn't be reached, or no compatible yt-dlp "
                    "release was found.", "MainWindow",
                )
            else:
                reason = tr("pip exited with an error.", "MainWindow")

            QMessageBox.critical(
                self, tr("Update Failed", "MainWindow"),
                tr(
                    "Couldn't update yt-dlp.\n\n{reason}\n\n"
                    "Last part of pip's output:\n{tail}", "MainWindow",
                ).format(reason=reason, tail=tail),
            )

        def on_error(err):
            self.log(f"yt-dlp update failed: {err}")
            QMessageBox.critical(
                self, tr("Update Failed", "MainWindow"),
                tr("Couldn't update yt-dlp:\n\n{error}", "MainWindow").format(error=err),
            )

        run_in_background(worker, on_done=on_done, on_error=on_error)

    # ------------------------------------------------------------------
    # App self-update: same shape as the yt-dlp flow above, but checks
    # APP_UPDATE_REPO's GitHub releases and applies a downloaded zip over
    # the running app's own files instead of a pip install.
    # ------------------------------------------------------------------

    def _on_auto_app_update_toggled(self, checked: bool) -> None:
        self.settings["auto_check_app_updates"] = checked

    def _on_app_update_channel_changed(self, channel: str) -> None:
        """Single handler for both the Help-menu radio group and the
        Settings → General combo. Writes the setting once and then
        syncs both UI representations, so picking "Beta" in either
        place is reflected in the other.

        Before this, the two controls were each wired to write to
        settings but nothing told the *other* control that the value
        had changed - flipping the radio button left the combo showing
        the old channel until Settings was reopened, and vice versa.
        Both signals are guarded with blockSignals during the sync so
        the second handler doesn't re-fire this one."""
        self.settings["app_update_channel"] = channel
        if hasattr(self, "_general_channel_combo"):
            combo = self._general_channel_combo
            if combo.currentText() != channel:
                combo.blockSignals(True)
                combo.setCurrentText(channel)
                combo.blockSignals(False)
        if hasattr(self, "_app_update_channel_actions"):
            for name, action in self._app_update_channel_actions.items():
                wanted = (name == channel)
                if action.isChecked() != wanted:
                    action.blockSignals(True)
                    action.setChecked(wanted)
                    action.blockSignals(False)

    def _maybe_auto_check_app_update(self) -> None:
        from core.utils import app_update_repo_configured
        if not app_update_repo_configured():
            return
        if not self._auto_app_update_action.isChecked():
            return
        last = self.settings.get("last_app_update_check", "")
        try:
            last_dt = datetime.fromisoformat(last) if last else None
        except ValueError:
            last_dt = None
        if last_dt is not None and last_dt.tzinfo is not None:
            # An offset-bearing stamp (hand-edited or imported) cannot be
            # subtracted from the naive datetime.now(); use local time.
            last_dt = last_dt.astimezone().replace(tzinfo=None)
        if last_dt and (datetime.now() - last_dt).total_seconds() < APP_UPDATE_CHECK_INTERVAL_SECONDS:
            return
        # L26: DO NOT stamp the timestamp here. The old code did, and
        # the consequence was that any failure to actually reach
        # GitHub — offline startup, corporate proxy blocking the API,
        # PyPI/CDN outage, malformed response — still marked the check
        # as "done for today". The next startup saw a timestamp less
        # than 24 hours old and skipped the check, so the user's app
        # silently stopped updating until the day after the outage.
        #
        # The same bug was already fixed on the yt-dlp side: see
        # _maybe_auto_check_ytdlp_update's on_success callback. Mirror
        # that shape here — _check_app_update now takes an on_success
        # callable, fired only when check_app_update returns a
        # completed status ("up_to_date" or "update_available"), not
        # when it returns "error".
        self._check_app_update(
            silent=True,
            on_success=self._record_app_check_timestamp,
        )

    def _record_app_check_timestamp(self) -> None:
        """L26: stamp a successful app update check, so the 24-hour
        auto-check window starts from a real check rather than an
        attempted one. Called from _check_app_update's on_done handler
        via the on_success callback; not called on the manual menu
        path, so a manual "Check now" doesn't reset the daily cadence.

        Mirrors _record_ytdlp_check_timestamp (see the yt-dlp side of
        this mixin) — the two paths are deliberately identical in
        shape so a future fix to one is easy to keep in sync."""
        self.settings["last_app_update_check"] = datetime.now().isoformat()

    def _check_app_update(self, silent: bool = False,
                          on_success: Optional[Callable[[], None]] = None) -> None:
        from core.utils import check_app_update, app_update_repo_configured
        if not app_update_repo_configured():
            if not silent:
                QMessageBox.information(
                    self, tr("Update Check", "MainWindow"),
                    tr("{app} update checking isn't configured yet (no release repo set).", "MainWindow").format(app=APP_NAME),
                )
            return

        channel = self.settings.get("app_update_channel", "Stable")
        current = __version__

        def worker():
            # check_app_update returns a typed result dict instead of
            # Optional[dict] (M4) - the run_in_background on_error path
            # is reserved for genuinely unexpected exceptions.
            return check_app_update(current, channel, proxy=self.options_panel.proxy())

        def on_done(result):
            # L26: fire on_success only when the check actually
            # completed. "error" means we couldn't tell — network down,
            # GitHub API unreachable, malformed response — and the
            # 24-hour window must not start. Same shape as the yt-dlp
            # path's on_success handling; a non-dict result (which
            # shouldn't happen but is possible if the worker returns
            # garbage) is treated the same as an error: don't stamp.
            if (on_success is not None
                    and isinstance(result, dict)
                    and result.get("status") in ("up_to_date", "update_available")):
                try:
                    on_success()
                except Exception as e:  # noqa: BLE001
                    self.log(f"{APP_NAME} update check: on_success callback failed: {e}")
            self._show_app_update_result(current, result, silent)

        def on_error(err):
            self.log(f"{APP_NAME} update check failed unexpectedly: {err}")
            if not silent:
                QMessageBox.critical(
                    self, tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=err),
                )

        run_in_background(worker, on_done=on_done, on_error=on_error)

    def _show_app_update_result(self, current: str, result: Optional[dict], silent: bool = False) -> None:
        from core.utils import parse_version

        if not isinstance(result, dict):
            self.log(f"{APP_NAME} update check returned an unexpected result: {result!r}")
            if not silent:
                QMessageBox.critical(
                    self, tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates.", "MainWindow"),
                )
            return

        status = result.get("status")

        if status == "error":
            message = result.get("error") or tr("Unknown error", "MainWindow")
            self.log(f"{APP_NAME} update check failed: {message}")
            if not silent:
                QMessageBox.critical(
                    self, tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=message),
                )
            return

        if status == "up_to_date":
            if not silent:
                QMessageBox.information(
                    self, tr("Update Check", "MainWindow"),
                    tr("{app} is up to date ({version}).", "MainWindow").format(app=APP_NAME, version=current),
                )
            return

        if status == "update_available":
            release = result.get("release") or {}
            if parse_version(release.get("version", "")) <= parse_version(current):
                if not silent:
                    QMessageBox.information(
                        self, tr("Update Check", "MainWindow"),
                        tr("{app} is up to date ({version}).", "MainWindow").format(app=APP_NAME, version=current),
                    )
                return

            self.log(f"{APP_NAME} {release.get('version')} is available (you have {current}).")
            if silent:
                self._show_notification(
                    tr("App Update Available", "MainWindow"),
                    tr("{app} {version} is available.", "MainWindow").format(
                        app=APP_NAME, version=release.get("version", ""),
                    ),
                    True,
                )
                return
            self._offer_app_update(current, release)
            return

        self.log(f"{APP_NAME} update check returned an unexpected status: {status!r}")
        if not silent:
            QMessageBox.critical(
                self, tr("Update Check", "MainWindow"),
                tr("Couldn't check for updates.", "MainWindow"),
            )

    def _offer_app_update(self, current: str, release: dict) -> None:
        """Show the update-available dialog and, if the user picks
        "Download & Install", hand the asset URL and (optional) expected
        checksum to _run_app_update."""
        notes = release.get("notes", "") or ""
        if len(notes) > 600:
            notes = notes[:600] + "..."
        box = QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setWindowTitle(tr("Update Available", "MainWindow"))
        box.setText(
            tr("{app} {version} is available (you have {current}).", "MainWindow").format(
                app=APP_NAME, version=release.get("version", "?"), current=current,
            )
        )
        if notes:
            box.setDetailedText(notes)
        view_btn = box.addButton(tr("View Release", "MainWindow"), QMessageBox.ActionRole)
        install_btn = None
        if release.get("asset_url"):
            install_btn = box.addButton(tr("Download && Install", "MainWindow"), QMessageBox.AcceptRole)
        box.addButton(tr("Skip", "MainWindow"), QMessageBox.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked is view_btn:
            import webbrowser
            if release.get("html_url"):
                webbrowser.open(release["html_url"])
        elif install_btn is not None and clicked is install_btn:
            self._run_app_update(release["asset_url"], release.get("expected_sha256"))

    def _restore_previous_version(self) -> None:
        from core.utils import get_app_install_dir, list_app_backups, restore_app_backup
        app_dir = get_app_install_dir()
        backups = list_app_backups(app_dir)
        if not backups:
            QMessageBox.information(self, tr("Previous version", "MainWindow"),
                                    tr("No earlier version is saved. A copy is kept each time the app updates itself.", "MainWindow"))
            return
        newest = backups[0]
        reply = QMessageBox.question(
            self, tr("Previous version", "MainWindow"),
            tr("Go back to the version from before the update of {when}?\n\n"
               "Your downloads and settings are not touched. The files being replaced are saved first, so you can "
               "switch forward again the same way. The app must be restarted afterwards.", "MainWindow").format(when=newest["when"]),
        )
        if reply != QMessageBox.Yes:
            return
        ok, message = restore_app_backup(app_dir, newest["name"])
        (QMessageBox.information if ok else QMessageBox.critical)(self, tr("Previous version", "MainWindow"), message)

    def _run_app_update(self, asset_url: str, expected_sha256: Optional[str] = None) -> None:
        from core.utils import download_and_apply_app_update, get_app_install_dir
        if expected_sha256:
            verification_note = tr(
                "Its checksum will be verified against the one the release published before anything is installed.",
                "MainWindow",
            )
        else:
            verification_note = tr(
                "This release didn't publish a checksum, so its contents can't be "
                "verified before installing - only proceed if you trust this update source.",
                "MainWindow",
            )
        reply = QMessageBox.question(
            self, tr("Install Update", "MainWindow"),
            tr(
                "This will download the update and overwrite the app's files "
                "(a backup of what's replaced is kept in a 'backups' folder next "
                "to the app). {note}\n\n"
                "The app will need to be restarted afterward.\n\nContinue?", "MainWindow",
            ).format(note=verification_note),
        )
        if reply != QMessageBox.Yes:
            return

        # get_app_install_dir, not get_base_path: an update written
        # into _MEIPASS on a one-file build would vanish with the
        # temp extraction directory before the user reopened the app.
        app_dir = get_app_install_dir()

        def worker():
            return download_and_apply_app_update(
                asset_url, app_dir, expected_sha256,
                proxy=self.options_panel.proxy(),
            )

        def on_done(result):
            ok, msg = result
            if ok:
                QMessageBox.information(self, tr("Update Installed", "MainWindow"), tr("{msg}\n\nPlease restart {app}.", "MainWindow").format(msg=msg, app=APP_NAME))
            else:
                QMessageBox.critical(self, tr("Update Failed", "MainWindow"), msg)

        run_in_background(worker, on_done=on_done)


# ============================================================================
# window helpers used only by the mixin below
# ============================================================================

def _extract_mdu_scheme_url(text: str) -> Optional[str]:
    """If `text` is an mdu:// URL of the form ``mdu://add?url=<url>``
    (or ``mdu://?url=<url>``), return the decoded, validated inner URL.
    Otherwise return None.

    Lets a "Send to Media Downloader" browser bookmarklet, an external
    tool, or a shell script feed a link into the app via a custom URL
    scheme. The scheme itself has to be registered with the OS (a
    packaging concern, not an app concern); this helper handles the
    format once the string has reached the app — whether via argv,
    the clipboard monitor, or a future IPC channel.

    Accepts both ``mdu://add?url=X`` (host=add) and ``mdu://?url=X``
    (host empty) because a bookmarklet can't reliably know which form
    the OS handler will forward.
    """
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text.lower().startswith("mdu://"):
        return None
    from urllib.parse import urlparse, parse_qs
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    params = parse_qs(parsed.query)
    url_values = params.get("url") or params.get("u")
    if not url_values:
        return None
    candidate = (url_values[0] or "").strip()
    if not candidate:
        return None
    ok, checked = validate_url(candidate)
    return checked if ok else None


# Phase 2: sidebar nav model. (key, icon_name, translated_label) rows.
# Kept as one module constant so _build_sidebar and _build_ui agree on
# order and count without threading tuples between them.
_NAV_ITEMS = (
    ("download", "download",    "Download"),
    ("queue",    "list-checks", "Queue"),
    ("torrents", "share-2",     "Torrents"),
    ("history",  "history",     "History"),
    ("tools",    "wrench",      "Tools"),
    ("settings", "settings",    "Settings"),
)


# Phase 3: thumbnail-fetch cap - a runaway 20MB "thumbnail" would sit in
# memory forever, so cap at 2MB, which is plenty for a cover image.
_MAX_THUMBNAIL_BYTES = 2_000_000


# Largest URL list file read on the GUI thread (import, command-line argument).


class _ThumbnailEmbedChoiceDialog(QDialog):
    """Small modal that explains the WebM/embed conflict and asks the
    user how to proceed. Two non-cancel options, plus a remember
    checkbox that persists the choice to settings.

    Kept as a module-level class so it can be unit-tested without
    spinning up the whole app. The static `ask` method returns
    (choice, remember) where choice is "mkv" | "skip" | "cancel"."""

    def __init__(self, reason: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Thumbnail embedding not supported", "MainWindow"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(12)

        header = QLabel(tr("Thumbnail embedding not supported for this format", "MainWindow"))
        header.setProperty("role", "header")
        header.setWordWrap(True)
        layout.addWidget(header)

        body_text = {
            "video_webm": tr(
                "You've chosen WebM as the video container. WebM can't hold "
                "an embedded thumbnail, so the thumbnail would be written "
                "next to the video instead of attached to it.",
                "MainWindow",
            ),
            "video_auto_maybe_webm": tr(
                "Your container is set to \"Auto\". YouTube's higher-quality "
                "streams (VP9 / AV1) merge into a .webm file, which can't "
                "hold an embedded thumbnail. H.264-only sources are fine, "
                "so this only affects some downloads.",
                "MainWindow",
            ),
            "audio_auto_maybe_webm": tr(
                "Your audio format is set to \"Auto (keep original)\". Most "
                "video sites serve the audio inside a .webm container, "
                "which can't hold an embedded thumbnail.",
                "MainWindow",
            ),
            "audio_wav": tr(
                "WAV files can't hold an embedded thumbnail. The thumbnail "
                "would be written next to the audio instead.",
                "MainWindow",
            ),
        }.get(reason, tr("The chosen format can't hold an embedded thumbnail.", "MainWindow"))

        body = QLabel(body_text)
        body.setWordWrap(True)
        layout.addWidget(body)

        layout.addSpacing(4)
        prompt = QLabel(tr("What would you like to do?", "MainWindow"))
        prompt.setProperty("role", "title")
        layout.addWidget(prompt)

        self.mkv_radio = QRadioButton(tr(
            "Switch to a compatible container (MKV for video, Opus for audio) and embed",
            "MainWindow",
        ))
        self.mkv_radio.setChecked(True)
        layout.addWidget(self.mkv_radio)

        mkv_hint = QLabel(tr(
            "Lossless remux — no re-encoding, no quality change. Only the "
            "container extension changes.",
            "MainWindow",
        ))
        mkv_hint.setProperty("role", "muted")
        mkv_hint.setWordWrap(True)
        mkv_hint.setIndent(24)
        layout.addWidget(mkv_hint)

        self.skip_radio = QRadioButton(tr(
            "Keep the current format and don't embed — download the thumbnail alongside",
            "MainWindow",
        ))
        layout.addWidget(self.skip_radio)

        skip_hint = QLabel(tr(
            "The image file stays next to the video or audio file instead "
            "of being attached.",
            "MainWindow",
        ))
        skip_hint.setProperty("role", "muted")
        skip_hint.setWordWrap(True)
        skip_hint.setIndent(24)
        layout.addWidget(skip_hint)

        self.remember_check = QCheckBox(tr("Remember my choice for future downloads", "MainWindow"))
        self.remember_check.setChecked(False)
        layout.addSpacing(6)
        layout.addWidget(self.remember_check)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
        )
        buttons.button(QDialogButtonBox.Ok).setText(tr("Continue", "MainWindow"))
        buttons.button(QDialogButtonBox.Ok).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self.deleteLater)

    @classmethod
    def ask(cls, parent, reason: str):
        dlg = cls(reason, parent)
        accepted = dlg.exec() == QDialog.Accepted
        if not accepted:
            return "cancel", False
        choice = "mkv" if dlg.mkv_radio.isChecked() else "skip"
        return choice, dlg.remember_check.isChecked()


# ============================================================================
# DownloaderWindowParts
# ============================================================================

class DownloaderWindowParts(UpdateCheckMixin):
    """Methods of DownloaderWindow moved out of main.py (see module docstring)."""


    # ------------------------------------------------------------------
    # Clipboard watching
    # ------------------------------------------------------------------

    def _api_controller(self):
        if getattr(self, "_api", None) is None:
            from tools import ApiController
            self._api = ApiController(self)
            QApplication.instance().aboutToQuit.connect(self._api.stop)
        return self._api

    def _on_api_toggled(self, checked: bool) -> None:
        port = int(self.settings.get("api_port", 8765) or 8765)
        error = self._api_controller().apply(checked, port)
        if error:
            self.log(error)
            self._toast(error, "error")
            blocker = self.api_check.blockSignals(True)
            self.api_check.setChecked(False)
            self.api_check.blockSignals(blocker)
        elif checked:
            self.log(f"Local API listening on {self._api.url}")

    def _install_browser_integration(self) -> None:
        """Register the native host, turn the local API on, and show how to load the extension."""
        from core import integration as browser_integration
        from core.base import APP_DATA_DIR
        try:
            browser_integration.install(APP_DATA_DIR)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr("Browser integration", "MainWindow"), str(exc))
            return
        self.api_check.setChecked(True)
        folder = browser_integration.extension_dir()
        QMessageBox.information(
            self, tr("Browser integration", "MainWindow"),
            tr("The app side is ready and the local API is on.\n\nNow add the extension from this folder:\n{folder}\n\n"
               "Chrome / Edge / Brave: open the extensions page, switch on Developer mode, choose \"Load unpacked\" and "
               "pick that folder.\nFirefox: open about:debugging, choose \"This Firefox\" > \"Load Temporary Add-on\" and "
               "pick manifest.json in that folder.", "MainWindow").replace("{folder}", str(folder)))

    def _build_associations_row(self) -> QWidget:
        """Which links and files open in this app, with the two buttons that change it (Windows only)."""
        from core import associations
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        title = QLabel(tr("Open magnet links, .torrent files and mdu:// links with this app:", "MainWindow"))
        title.setWordWrap(True)
        head.addWidget(title, 1)
        self.assoc_register_btn = QPushButton(tr("Register", "MainWindow"))
        self.assoc_register_btn.setToolTip(tr("Adds this app to Windows' Default apps list and claims every type nobody has chosen yet. Needs no administrator rights.", "MainWindow"))
        self.assoc_register_btn.clicked.connect(self._register_associations)
        head.addWidget(self.assoc_register_btn)
        self.assoc_default_btn = QPushButton(tr("Open Default apps", "MainWindow"))
        self.assoc_default_btn.setToolTip(tr("Windows keeps the last choice you made for each type. Open the page where you can pick this app.", "MainWindow"))
        self.assoc_default_btn.clicked.connect(self._open_default_apps)
        head.addWidget(self.assoc_default_btn)
        col.addLayout(head)
        self.assoc_status_label = QLabel()
        self.assoc_status_label.setWordWrap(True)
        self.assoc_status_label.setProperty("role", "caption")
        col.addWidget(self.assoc_status_label)
        supported = associations.supported()
        self.assoc_register_btn.setEnabled(supported)
        self.assoc_default_btn.setEnabled(supported)
        self._refresh_associations()
        return box

    def _refresh_associations(self) -> None:
        from core import associations
        if not associations.supported():
            self.assoc_status_label.setText(tr("Available on Windows.", "MainWindow"))
            return
        current = associations.status()
        parts = []
        for key, label in associations.labels():
            parts.append(("\u2713 " if current.get(key) else "\u2717 ") + tr(label, "MainWindow"))
        text = "    ".join(parts)
        if not all(current.values()):
            text += "\n" + tr("A cross means another program is set for that type. Use Open Default apps and pick this app.", "MainWindow")
        self.assoc_status_label.setText(text)

    def _register_associations(self) -> None:
        from core import associations
        try:
            current = associations.register()
        except OSError as exc:
            QMessageBox.warning(self, tr("Links and files", "MainWindow"), str(exc))
            return
        self._refresh_associations()
        if all(current.values()):
            self._toast(tr("Magnet links, .torrent files and mdu:// links now open in this app.", "MainWindow"), "success")
        else:
            self._toast(tr("Registered. Windows still uses another program for some types: open Default apps to switch.", "MainWindow"), "warning")

    def _open_default_setup(self) -> None:
        from setup_dialog import DefaultSetupDialog
        from core.base import save_settings
        dialog = DefaultSetupDialog(self.settings, save_settings, self, on_changed=self._after_default_setup)
        dialog.exec()

    def _apply_global_hotkey(self) -> str:
        """(Re)register the hotkey from the settings. Returns "" or the reason it could not be used."""
        from hotkey import GlobalHotkey
        if getattr(self, "_hotkey", None) is None:
            self._hotkey = GlobalHotkey(self._hotkey_add_clipboard)
            QApplication.instance().aboutToQuit.connect(self._hotkey.unregister)
        text = self.settings.get("global_hotkey", "")
        if not text:
            self._hotkey.unregister()
            return ""
        error = self._hotkey.register(text)
        if error:
            self.log(f"Hotkey: {error}")
        return error

    def _configure_hotkey(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        from core.base import save_settings
        from hotkey import DEFAULT_HOTKEY, parse_hotkey
        current = self.settings.get("global_hotkey", "")
        text, ok = QInputDialog.getText(
            self, tr("Hotkey to add the copied link", "MainWindow"),
            tr("Copy a link anywhere, press this key combination, and it is added to the queue without opening the "
               "window. Example: {example}. Leave empty to turn it off.", "MainWindow").format(example=DEFAULT_HOTKEY),
            text=current or DEFAULT_HOTKEY,
        )
        if not ok:
            return
        text = text.strip()
        if text and parse_hotkey(text) is None:
            QMessageBox.warning(self, tr("Hotkey", "MainWindow"),
                                tr("Use Ctrl, Alt or Win plus a letter, digit or F-key.", "MainWindow"))
            return
        self.settings["global_hotkey"] = text
        error = self._apply_global_hotkey()
        if error:
            self.settings["global_hotkey"] = current
            self._apply_global_hotkey()
            QMessageBox.warning(self, tr("Hotkey", "MainWindow"), error)
            return
        save_settings(self.settings)
        self._toast(tr("Hotkey is on: {k}", "MainWindow").format(k=text) if text else tr("Hotkey is off.", "MainWindow"), "success")
        from hotkey import altgr_risk
        if text and altgr_risk(text):
            self._toast(tr("On some keyboard layouts Ctrl+Alt is the AltGr key, so this combination can stop that "
                           "character from being typed. If that happens, pick another combination.", "MainWindow"), "warning")

    def _hotkey_add_clipboard(self) -> list:
        """The hotkey was pressed: queue the links on the clipboard. Never raises or focuses the window."""
        from core.utils import extract_urls_from_text
        from tools import WindowBackend
        try:
            text = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            text = ""
        urls = [u for u in extract_urls_from_text(text) if u.lower().startswith(("http://", "https://"))
                and self._url_allowed(u)]
        if not urls:
            self._show_notification(APP_NAME, tr("No web link on the clipboard. Copy a link, then press the hotkey.", "MainWindow"), False)
            return []
        return WindowBackend(self).add_urls(urls, None)

    def _after_default_setup(self) -> None:
        """The setup turned the local API on in the settings; make the checkbox (and so the server) follow,
        otherwise the next settings save would read the old checkbox and turn it off again."""
        if self.settings.get("api_enabled") and not self.api_check.isChecked():
            self.api_check.setChecked(True)
        self._refresh_associations_safe()

    def _make_default_after_wizard(self) -> None:
        """The user ticked "make default" in the first-run wizard: do it, then show what is left (the extension)."""
        from core import defaults
        from core.base import APP_DATA_DIR, save_settings
        errors = defaults.apply_fixes(self.settings, APP_DATA_DIR)
        save_settings(self.settings)
        self._after_default_setup()
        if errors:
            self.log("Default setup: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))
        self._open_default_setup()

    def _set_lan_access(self, enabled: bool) -> str:
        """Switch network access for paired phones on or off. Returns an error text or ''.
        The setting is only kept when the server accepted it."""
        from core.base import save_settings
        previous = bool(self.settings.get("lan_enabled", False))
        self.settings["lan_enabled"] = bool(enabled)
        port = int(self.settings.get("api_port", 8765) or 8765)
        if enabled and not self.api_check.isChecked():
            self.api_check.setChecked(True)          # toggling starts the server with the new setting
            error = "" if self.api_check.isChecked() else tr("The local API could not start.", "MainWindow")
        else:
            error = self._api_controller().apply(self.api_check.isChecked(), port)
        if error:
            self.settings["lan_enabled"] = previous
        save_settings(self.settings)
        return error

    def _open_pairing(self) -> None:
        from reach_dialogs import PairDialog
        controller = self._api_controller()
        port = int(self.settings.get("api_port", 8765) or 8765)
        PairDialog(controller.pairing, port, bool(self.settings.get("lan_enabled", False)),
                   self._set_lan_access, self).exec()

    def _open_privacy(self) -> None:
        from reach_dialogs import PrivacyDialog
        from core import integration
        from core.base import APP_DATA_DIR, load_stats
        PrivacyDialog(integration.extension_dir() / "manifest.json", load_stats(), APP_DATA_DIR, self).exec()

    def _refresh_associations_safe(self) -> None:
        if hasattr(self, "assoc_status_label"):
            self._refresh_associations()

    def _check_default_setup(self) -> None:
        """A quiet health check after start: repair what is ours and stale, remind at most once a day."""
        from core import defaults
        from core.base import APP_DATA_DIR, save_settings
        try:
            repaired = defaults.repair(self.settings, APP_DATA_DIR)
            if repaired:
                self.log("Repaired default-download-manager setup: " + ", ".join(repaired))
            from setup_dialog import maybe_nag
            maybe_nag(self, self.settings, save_settings)
        except Exception as exc:  # noqa: BLE001 - a health check must never break startup
            self.log(f"Default setup check skipped: {exc}")

    def _open_default_apps(self) -> None:
        from core import associations
        if not associations.open_default_apps():
            self._toast(tr("Could not open Windows Settings.", "MainWindow"), "error")

    def _copy_api_token(self) -> None:
        QApplication.clipboard().setText(self._api_controller().token)
        self._toast(tr("API token copied.", "MainWindow"), "info")

    def _on_clipboard_monitor_toggled(self, checked: bool) -> None:
        if checked:
            try:
                self._last_seen_clipboard = QApplication.clipboard().text()
            except Exception:  # noqa: BLE001
                self._last_seen_clipboard = ""
            self._clipboard_timer.start(1200)
            self.log("Clipboard watching enabled - copy a video link to auto-add it.")
        else:
            self._clipboard_timer.stop()

    def _poll_clipboard(self) -> None:
        try:
            current = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            current = self._last_seen_clipboard
        if current != self._last_seen_clipboard:
            self._last_seen_clipboard = current
            candidate = current.strip()
            mdu_target = _extract_mdu_scheme_url(candidate)
            if mdu_target:
                if (normalize_url(mdu_target) not in self._ignored_urls
                        and self._url_allowed(mdu_target)):
                    self._insert_url_line(mdu_target)
                    self.log(f"Clipboard: added {mdu_target} (from mdu:// link)")
                    self._toast(
                        tr("Added from clipboard: {url}", "MainWindow").format(
                            url=mdu_target),
                        "info",
                    )
                return
            already_in_box = candidate in self.url_text.toPlainText()
            if already_in_box:
                return
            for url in self._extract_url_candidates(candidate):
                if normalize_url(url) in self._ignored_urls:
                    continue
                if not self._url_allowed(url):
                    self.log(f"Clipboard: blocked by URL host rules: {url}")
                    continue
                if self.history_widget.url_in_history(url):
                    self.log(f"Clipboard: {url} was already downloaded before - added anyway, remove if not wanted.")
                self._insert_url_line(url)
                self.log(f"Clipboard: added {url}")
                self._toast(
                    tr("Added from clipboard: {url}", "MainWindow").format(url=url),
                    "info",
                )

    # ------------------------------------------------------------------
    # Watch folder
    # ------------------------------------------------------------------

    def _browse_watch_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose folder to watch", self.watch_folder_edit.text())
        if path:
            self.watch_folder_edit.setText(path)

    def _on_watch_folder_toggled(self, checked: bool) -> None:
        self.watch_folder_edit.setEnabled(checked)
        self.watch_folder_browse_btn.setEnabled(checked)
        self._refresh_watch_folder_timer()

    def _on_watch_folder_path_changed(self, _text: str) -> None:
        """Restart the watch-folder poll when the path edit changes.

        Called for every keystroke, paste, and Browse-selected path.
        Clearing `_watch_folder_seen` here means a file that was
        already sitting in the newly-picked folder is processed on the
        next tick rather than being skipped as if it had been seen
        before - the seen-cache is keyed by full path, so the entries
        from a previous folder would never have matched anyway, but
        clearing it makes the transition explicit.
        """
        self._watch_folder_seen.clear()
        self._refresh_watch_folder_timer()

    # ------------------------------------------------------------------
    # Item 43: metered-connection detection
    # ------------------------------------------------------------------

    def _setup_metered_detection(self) -> None:
        """Initialise QNetworkInformation and wire its isMeteredChanged
        signal to _on_metered_changed.

        Safe to call when PySide6.QtNetwork is unavailable (very old
        PySide6), when the platform backend refuses to load, or when
        the backend doesn't support the Metered feature. In every
        failure case `self._qnetinfo` stays None and the settings
        toggle becomes a harmless no-op.

        Loading the backend: Qt 6.7 deprecated
        QNetworkInformation.load(features) - the feature-flag argument
        was never actually honored by the backends (they always loaded
        whatever they could and ignored the filter), so the correct
        call is QNetworkInformation.loadDefaultBackend(). We prefer
        it when it exists and fall back to the older API with the
        deprecation warning suppressed on older PySide6 builds, since
        the observable outcome (loaded vs not) is identical either
        way and the Metered support check below is what actually
        decides whether the feature is usable."""
        try:
            from PySide6.QtNetwork import QNetworkInformation
        except ImportError:
            return
        try:
            if hasattr(QNetworkInformation, "loadDefaultBackend"):
                # Qt 6.7+ (and PySide6 versions that ship with it).
                # Returns False when no platform backend is available
                # (e.g. a minimal Linux image without NetworkManager,
                # or a headless CI runner with no network at all).
                if not QNetworkInformation.loadDefaultBackend():
                    return
            else:
                # Qt 6.1-6.6 / older PySide6: fall back to the
                # deprecated call. The warning it emits is a Qt
                # version marker, not an actionable signal to the
                # user - the app's behaviour is identical either way,
                # so suppressing it here avoids polluting stderr on
                # every launch for users who can't upgrade PySide6.
                import warnings
                with warnings.catch_warnings():
                    warnings.filterwarnings(
                        "ignore",
                        category=DeprecationWarning,
                        message=r".*QNetworkInformation\.load.*",
                    )
                    if not QNetworkInformation.load(
                        QNetworkInformation.Feature.Metered,
                    ):
                        return
            info = QNetworkInformation.instance()
        except (RuntimeError, AttributeError):
            return
        if info is None:
            return
        try:
            if not info.supports(QNetworkInformation.Feature.Metered):
                return
        except AttributeError:
            return
        self._qnetinfo = info
        info.isMeteredChanged.connect(self._on_metered_changed)
        # The "Pause on metered" checkbox is created disabled (its
        # setEnabled call in _build_automation_box ran while
        # `_qnetinfo` was still None, i.e. before this method had a
        # chance to detect whether the backend supports the feature).
        # Now that detection has succeeded, enable the checkbox so
        # the user can actually tick it. Only the *enabled* state
        # depends on detection — the *checked* state is restored
        # separately further down in __init__.
        if hasattr(self, "pause_on_metered_check"):
            self.pause_on_metered_check.setEnabled(True)
        # Apply the initial state so a user who launched on an already-
        # metered connection sees the hold immediately.
        if self.settings.get("pause_on_metered", False) and info.isMetered():
            self.queue_manager.set_metered_hold(True)

    def _on_metered_changed(self, metered: bool) -> None:
        if not self.settings.get("pause_on_metered", False):
            return
        self.queue_manager.set_metered_hold(metered)
        if metered:
            self.log("Connection is metered; holding the queue.")
        else:
            self.log("Connection is no longer metered; releasing the queue.")

    def _check_battery(self) -> None:
        """Hold the queue while on battery (when the setting is on); run by a timer and when the setting changes."""
        from core.utils import on_battery
        enabled = bool(self.settings.get("pause_on_battery", False))
        if enabled and getattr(self, "_battery_timer", None) is None:
            from PySide6.QtCore import QTimer
            self._battery_timer = QTimer(self)
            self._battery_timer.setInterval(30_000)
            self._battery_timer.timeout.connect(self._check_battery)
            self._battery_timer.start()
        self.queue_manager.set_battery_hold(enabled and on_battery())

    def _on_pause_on_battery_toggled(self, checked: bool) -> None:
        self.settings["pause_on_battery"] = bool(checked)
        self._check_battery()

    def _on_pause_on_metered_toggled(self, checked: bool) -> None:
        self.settings["pause_on_metered"] = bool(checked)
        if self._qnetinfo is None:
            return
        if checked:
            self.queue_manager.set_metered_hold(self._qnetinfo.isMetered())
        else:
            self.queue_manager.set_metered_hold(False)

    # ------------------------------------------------------------------
    # Phase 7 item 11: remote notification webhook
    # ------------------------------------------------------------------

    def _on_webhook_event(self, event_kind: str, title: str, success: bool) -> None:
        """Fire the configured webhook (if any) for this event.

        Runs the HTTP POST on the heavy pool so a slow endpoint or an
        unreachable host can't block the GUI. The result is logged but
        never surfaced as a notification: a webhook failure is the
        user's own configuration problem and shouldn't be mixed into
        the app's normal error reporting.
        """
        url = str(self.settings.get("webhook_url", "") or "").strip()
        if not url or not url.startswith("https://"):
            return
        if event_kind not in (self.settings.get("webhook_events") or []):
            return
        payload = {
            "event": event_kind,
            "title": title,
            "success": success,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "app": APP_NAME,
            "version": __version__,
        }
        from core.services import heavy_pool
        proxy = self.options_panel.proxy()   # read on the GUI thread
        run_in_background(
            self._post_webhook, url, payload, proxy,
            on_done=lambda result: self._on_webhook_done(event_kind, result),
            pool=heavy_pool,
        )

    def _post_webhook(self, url: str, payload: dict, proxy: str = ""):
        """Worker-thread body. Returns (ok, status_or_error).

        `proxy` is the string captured on the GUI thread by
        `_on_webhook_event`. This method must not read any Qt widget
        itself - it runs on a worker thread.
        """
        import json
        import urllib.error
        import urllib.request
        from core.utils import build_proxy_opener
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": f"{APP_NAME.replace(' ', '-')}/{__version__}",
                },
            )
            opener = build_proxy_opener(proxy)
            with opener.open(req, timeout=10) as resp:
                return True, getattr(resp, "status", 200)
        except urllib.error.HTTPError as error:
            error.close()          # the error owns the response body; release it
            return False, f"HTTP {error.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return False, str(error)

    def _on_webhook_done(self, event_kind: str, result) -> None:
        ok, detail = result if isinstance(result, tuple) else (False, result)
        if ok:
            self.log(f"Webhook: {event_kind} delivered (HTTP {detail}).")
        else:
            # Log only - a webhook failure shouldn't interrupt the user.
            self.log(f"Webhook: {event_kind} failed: {detail}")

    def _on_close_behavior_changed(self, _index: int) -> None:
        value = self.close_behavior_combo.currentData() or "tray_always"
        self.settings["close_behavior"] = value
        # Keep the legacy key in sync so any code that still reads it
        # (including a downgrade to an older app version) sees a
        # consistent answer.
        self.settings["minimize_to_tray"] = value != "quit"
        # Settings are otherwise written only on a clean exit. With "minimize to tray" the app often never
        # exits normally (killed, crashed, closed from a terminal), so the choice would silently revert.
        self._save_settings_now()

    def _on_completion_action_changed(self, _index: int) -> None:
        action = self.completion_action_combo.currentData() or "none"
        if action != "none":
            # Explicit confirmation so a user who clicked by accident
            # isn't surprised when their machine powers off later.
            verb = tr("shut down", "MainWindow") if action == "shutdown" \
                   else tr("sleep", "MainWindow")
            reply = QMessageBox.question(
                self, tr("Confirm automatic action", "MainWindow"),
                tr(
                    "When the queue finishes, the computer will {verb} "
                    "after the configured delay. You can cancel from the "
                    "banner on the Download page.\n\nEnable this?",
                    "MainWindow",
                ).format(verb=verb),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                self.completion_action_combo.blockSignals(True)
                self.completion_action_combo.setCurrentIndex(0)
                self.completion_action_combo.blockSignals(False)
                self.settings["completion_action"] = "none"
                return
        self.settings["completion_action"] = action

    def _on_completion_delay_changed(self, value: int) -> None:
        self.settings["completion_action_delay_seconds"] = int(value)

    def _on_webhook_url_changed(self, text: str) -> None:
        """Persist the webhook URL, refusing HTTP. The field's
        validation happens on every keystroke; a red border shows the
        problem but the value is still stored so a partial URL doesn't
        silently get lost."""
        value = (text or "").strip()
        # Flag non-HTTPS with a red border (same pattern as the
        # custom-speed field).
        invalid = bool(value) and not value.startswith("https://")
        self.webhook_url_edit.setProperty("invalid", invalid)
        self.webhook_url_edit.style().unpolish(self.webhook_url_edit)
        self.webhook_url_edit.style().polish(self.webhook_url_edit)
        # Store only well-formed values, so a stray "http://" doesn't
        # get saved and then silently used as a webhook.
        self.settings["webhook_url"] = value if (not value or not invalid) else ""

    def _on_webhook_events_changed(self, _checked: bool) -> None:
        self.settings["webhook_events"] = [
            key for key, check in self._webhook_event_checks.items()
            if check.isChecked()
        ]

    # ------------------------------------------------------------------
    # Item 44: storage cleanup
    # ------------------------------------------------------------------

    def _on_storage_warning(self, folder: str, free_bytes: int) -> None:
        """Turn the low-disk signal into a persistent banner + an
        actionable toast. Both call _open_storage_cleanup, which
        offers three non-destructive options."""
        self._show_banner(
            "low_disk", "warning",
            tr(
                "Low disk space ({free} free at {folder}).",
                "MainWindow",
            ).format(free=format_size(free_bytes), folder=folder),
            tr("Clean up...", "MainWindow"),
            lambda: self._open_storage_cleanup(folder),
        )
        self._toast(
            tr(
                "Low disk space: {free} free at {folder}.",
                "MainWindow",
            ).format(free=format_size(free_bytes), folder=folder),
            "warning",
            tr("Clean up...", "MainWindow"),
            lambda: self._open_storage_cleanup(folder),
            duration_ms=12000,
        )

    def _open_storage_cleanup(self, folder: str) -> None:
        from dialogs import StorageCleanupDialog
        dlg = StorageCleanupDialog(
            folder, self.queue_manager,
            history=self.history_widget.history,
            on_changed=self.history_widget.save_now,
            parent=self,
        )
        dlg.exec()


    def _refresh_watch_folder_timer(self) -> None:
        """Start or stop the watch-folder poll from the current state.

        Shared by the checkbox's toggled handler and the path edit's
        textChanged handler so the timer's state always matches
        (checkbox checked AND path non-empty). The log line fires only
        on the inactive-to-active transition, so typing a path one
        character at a time doesn't spam the developer console.

        Before this existed, the timer was started or stopped only
        from the checkbox handler. Every way of arriving at
        "checked + non-empty path" that didn't go through that handler
        - most notably Browse-picking a folder after ticking the box -
        silently left the timer stopped."""
        should_run = (
            self.watch_folder_check.isChecked()
            and bool(self.watch_folder_edit.text().strip())
        )
        if should_run:
            if not self._watch_folder_timer.isActive():
                self.log("Watch folder enabled - links added to files there will be queued automatically.")
                self._watch_folder_timer.start(WATCH_FOLDER_POLL_MS)
        else:
            self._watch_folder_timer.stop()

    def _poll_watch_folder(self) -> None:
        # M20: bail out early on an empty path or a path that isn't a
        # real directory. Path("").glob("*.txt") either raises or (on
        # some platforms) silently resolves to the cwd and starts
        # watching the app folder; a typo'd or deleted path was
        # quietly skipped with no indication the feature was doing
        # nothing.
        text = self.watch_folder_edit.text().strip()
        if not text:
            return
        folder = Path(text)
        if not folder.is_dir():
            # The folder may have been deleted or renamed after being
            # chosen. Stop the timer so we're not waking up every
            # WATCH_FOLDER_POLL_MS to do nothing; toggling the checkbox
            # or fixing the path restarts it.
            if self._watch_folder_timer.isActive():
                self._watch_folder_timer.stop()
                self.log(f"Watch folder stopped: {folder} is not a directory.")
            return
        try:
            candidates = list(folder.glob("*.txt")) + list(folder.glob("*.url")) + list(folder.glob("*.list"))
        except OSError:
            candidates = []

        for path in candidates:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if self._watch_folder_seen.get(str(path)) == mtime:
                continue
            try:
                # R-DoS: cap the read at 1 MB, same as the drop handler
                # (url_drop_text_edit._read_text_file_safely). A 1 GB
                # .txt dropped into a watched folder would otherwise be
                # read fully into memory and regex-scanned synchronously
                # on the GUI thread, freezing the UI. Not a code-exec
                # risk - extracted URLs go through the same validate_url
                # / extract_urls_from_text gates as pasted links - but a
                # filesystem-level DoS.
                with open(path, "rb") as f:
                    raw = f.read(1024 * 1024)
                text = raw.decode("utf-8", errors="ignore")
            except OSError:
                continue
            self._watch_folder_seen[str(path)] = mtime
            links = [u.rstrip(").,;'\"") for u in WATCH_FOLDER_URL_RE.findall(text)]
            links = [u for u in links if u.startswith("http")]
            links = [u for u in links if normalize_url(u) not in self._ignored_urls]
            links = [u for u in links if self._url_allowed(u)]
            if links:
                for url in links:
                    self._insert_url_line(url)
                self.log(f"Watch folder: added {len(links)} link(s) from {path.name}")
                self._toast(
                    tr("Added {count} link(s) from {name}", "MainWindow")
                        .format(count=len(links), name=path.name),
                    "info",
                )


    def _export_urls(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Export URLs", "MainWindow"), "urls.txt", tr("Text files (*.txt)", "MainWindow"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.url_text.toPlainText())
            self.log(f"Exported URLs to {path}")
        except OSError as e:
            self.log(f"Export failed: {e}")


    def _export_queue_report(self, fmt: str = "") -> None:
        """Item 47: export the current queue as JSON, CSV, or HTML.

        Called from the Queue page's More menu with an explicit format.
        When invoked without one (e.g. from a future keyboard shortcut)
        a small format chooser opens.
        """
        from core.media import generate_report
        from PySide6.QtWidgets import QInputDialog
        if not fmt:
            formats = ["JSON", "CSV", "HTML"]
            choice, ok = QInputDialog.getItem(
                self, tr("Queue Report", "MainWindow"),
                tr("Format:", "MainWindow"), formats, 0, False,
            )
            if not ok:
                return
            fmt = choice.lower()
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save queue report", "MainWindow"),
            f"queue-report.{fmt}",
            f"{fmt.upper()} (*.{fmt})",
        )
        if not path:
            return
        try:
            content = generate_report(self.queue_manager.queue_items, fmt)
        except ValueError as e:
            QMessageBox.critical(
                self, tr("Queue Report", "MainWindow"), str(e),
            )
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            QMessageBox.critical(
                self, tr("Queue Report", "MainWindow"), str(e),
            )
            return
        self.log(f"Queue report exported to {path}.")

    def _export_job_file(self) -> None:
        """Item 48: write the current URL box + panel snapshot as a
        reusable job file."""
        from core.queue_manager import export_job_file
        urls = self._extract_url_candidates(self.url_text.toPlainText())
        if not urls:
            QMessageBox.information(
                self, tr("Export Job File", "MainWindow"),
                tr("No URLs to export.", "MainWindow"),
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Export job file", "MainWindow"),
            "batch.jobs.json", "JSON (*.json)",
        )
        if not path:
            return
        panel_settings = _scrub_download_settings({
            "panel": self.options_panel.current_settings_dict(),
            "folder": self.folder_edit.text(),
        })
        ok, message = export_job_file(path, urls, panel_settings)
        if not ok:
            QMessageBox.critical(
                self, tr("Export Job File", "MainWindow"), message,
            )
            return
        self.log(message)

    def _import_job_file(self) -> None:
        """Item 48: load URLs and options from a saved job file."""
        from core.queue_manager import import_job_file
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Import job file", "MainWindow"),
            "", "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message, payload = import_job_file(path)
        if not ok or payload is None:
            QMessageBox.critical(
                self, tr("Import Job File", "MainWindow"), message,
            )
            return
        # Apply the options first so subsequent URL checks reflect them.
        options = payload.get("options") or {}
        panel_settings = options.get("panel") if isinstance(options, dict) else None
        if isinstance(panel_settings, dict) and panel_settings:
            self.options_panel.apply_settings(panel_settings)
            self._refresh_all_quality_options()
        # C4: the folder from an imported file used to be applied
        # silently. Since a job file is typically shared between
        # machines (that's the point of the export), the folder path
        # in it usually belongs to the *author's* filesystem, not the
        # recipient's. Ask before replacing the local folder with one
        # that may not exist and that the user didn't choose.
        if isinstance(options, dict) and options.get("folder"):
            imported_folder = str(options["folder"]).strip()
            current_folder = self.folder_edit.text().strip()
            if imported_folder and imported_folder != current_folder:
                reply = QMessageBox.question(
                    self,
                    tr("Import Job File - Folder", "MainWindow"),
                    tr(
                        "This job file was saved with a download folder:\n\n"
                        "    {folder}\n\n"
                        "Your current folder is:\n\n"
                        "    {current}\n\n"
                        "Switch to the job file's folder?",
                        "MainWindow",
                    ).format(folder=imported_folder, current=current_folder),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply == QMessageBox.Yes:
                    self.folder_edit.setText(imported_folder)
                    self.log(
                        f"Imported job file: folder changed to {imported_folder}."
                    )
                else:
                    self.log(
                        "Imported job file: folder kept (job file suggested "
                        f"{imported_folder})."
                    )
        # Then add the URLs. _insert_url_line deduplicates.
        added = 0
        for job in payload["jobs"]:
            before = self.url_text.toPlainText()
            self._insert_url_line(job["url"])
            if self.url_text.toPlainText() != before:
                added += 1
        self._show_page("download")
        self._toast(
            tr("Imported {n} job(s) from {name}.", "MainWindow").format(
                n=added, name=Path(path).name,
            ),
            "success",
        )
        self.log(message)

    # ------------------------------------------------------------------
    # Phase 7 item 13: comprehensive export/import
    # ------------------------------------------------------------------

    def _export_everything(self) -> None:
        from core.services import export_all
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Export Everything", "MainWindow"),
            "media-downloader-export.json",
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message = export_all(self._current_settings_dict(), path)
        if not ok:
            QMessageBox.critical(
                self, tr("Export Everything", "MainWindow"), message,
            )
            return
        self._toast(
            tr(
                "Exported settings, profiles, rules, and site defaults "
                "to {path}. Credentials have been stripped.",
                "MainWindow",
            ).format(path=Path(path).name),
            "success",
        )
        self.log(message)

    def _import_everything(self) -> None:
        from core.services import load_export_file, describe_payload
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Import Everything", "MainWindow"),
            "", "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message, payload = load_export_file(path)
        if not ok or payload is None:
            QMessageBox.critical(
                self, tr("Import Everything", "MainWindow"), message,
            )
            return
        summary = describe_payload(payload)
        reply = QMessageBox.question(
            self, tr("Import Everything", "MainWindow"),
            tr(
                "The file at {name} contains:\n\n{summary}\n\n"
                "Importing will overwrite your current settings, "
                "profiles, rules, site defaults, and ignored URLs. "
                "Cookie profiles will be imported without file paths, "
                "so you'll need to re-point each one.\n\n"
                "Proceed?",
                "MainWindow",
            ).format(name=Path(path).name, summary=summary),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        failed = self._apply_export_payload(payload)
        if failed:
            self._toast(
                tr("Imported from {name}, but these parts could not be applied: {parts}. "
                   "See the log for details.", "MainWindow").format(
                    name=Path(path).name, parts=", ".join(failed),
                ),
                "warning",
            )
            return
        self._toast(
            tr("Imported everything from {name}.", "MainWindow").format(
                name=Path(path).name,
            ),
            "success",
        )

    def _apply_export_payload(self, payload: dict) -> list:
        """Apply the sections of a comprehensive export. Each section
        is applied independently; if one fails the others still go
        through, and the failure is logged. This is deliberate - a
        partially-imported state (say, settings updated but profiles
        failed) is more useful than a full rollback that leaves the
        user with nothing."""
        from core.base import (
            validate_settings, save_download_profiles, save_cookie_profiles,
            save_url_rules, save_ignored_urls,
        )
        failed: list = []
        # 1. Settings.
        try:
            current = self._current_settings_dict()
            merged = validate_settings(payload["settings"], base=current)
            self.settings = merged
            self._apply_window_level_settings(self.settings)
            self.log("Comprehensive import: settings applied.")
        except Exception as e:  # noqa: BLE001
            failed.append(tr("settings", "MainWindow"))
            self.log(f"Comprehensive import: settings failed: {e}")
        # 2. Download profiles.
        try:
            # BUG-50: merge by id instead of replacing the whole list, so
            # a file without this section (or with an empty one) can't wipe
            # the profiles you already have.
            from core.services import merge_download_profiles
            from core.base import load_download_profiles as _load_profiles
            if save_download_profiles(merge_download_profiles(
                    _load_profiles(), payload.get("download_profiles"))):
                self._refresh_download_profile_combo()
                self.log("Comprehensive import: download profiles applied.")
            else:
                self.log("Comprehensive import: download profiles could not be saved.")
                failed.append(tr("download profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: download profiles failed: {e}")
            failed.append(tr("download profiles", "MainWindow"))
        # 3. Cookie profiles.
        #
        # X2: preserve the local file_path when a profile with the same
        # id already exists. The export intentionally strips file_path
        # (it's an absolute path under the exporting machine's home
        # directory), but if this import is onto the *same* machine
        # that produced it, the local path still points at a working
        # cookie file. Overwriting unconditionally would blank a path
        # that the user is actively using.
        try:
            from core.base import load_cookie_profiles as _load_cookie_profiles
            existing_profiles = {
                p["id"]: p for p in _load_cookie_profiles()
                if isinstance(p, dict) and p.get("id")
            }
            merged_profiles = []
            for incoming in payload["cookie_profiles"]:
                if not isinstance(incoming, dict):
                    continue
                entry = dict(incoming)
                prior = existing_profiles.get(entry.get("id"))
                if prior and prior.get("file_path"):
                    entry["file_path"] = prior["file_path"]
                merged_profiles.append(entry)
            if save_cookie_profiles(merged_profiles):
                self.log("Comprehensive import: cookie profiles applied.")
            else:
                self.log("Comprehensive import: cookie profiles could not be saved.")
                failed.append(tr("cookie profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: cookie profiles failed: {e}")
            failed.append(tr("cookie profiles", "MainWindow"))
        # 4. URL rules.
        try:
            if save_url_rules(payload["url_rules"]):
                self._url_rules = load_url_rules()
                self._schedule_scan()
                self.log("Comprehensive import: URL rules applied.")
            else :
                failed.append(tr("URL rules", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: URL rules failed: {e}")
            failed.append(tr("URL rules", "MainWindow"))
        # 5. Site profiles.
        try:
            from core.base import save_site_profiles
            if save_site_profiles(payload["site_profiles"]):
                self.log("Comprehensive import: site profiles applied.")
            else :
                failed.append(tr("site profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: site profiles failed: {e}")
            failed.append(tr("site profiles", "MainWindow"))
        # 6. Ignored URLs.
        try:
            if save_ignored_urls(payload["ignored_urls"]):
                self._ignored_urls = set(load_ignored_urls())
                self.log("Comprehensive import: ignored URLs applied.")
            else :
                failed.append(tr("ignored URLs", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: ignored URLs failed: {e}")
            failed.append(tr("ignored URLs", "MainWindow"))
        return failed

    # ------------------------------------------------------------------
    # Theming
    # ------------------------------------------------------------------

    def _glass_options_changed(self) -> None:
        """The OS high-contrast mode (or a glass option) changed: build the stylesheet again, once, after the
        current event (the signal may arrive from inside a paint)."""
        if getattr(self, "_glass_reapply_pending", False):
            return
        self._glass_reapply_pending = True

        def again():
            self._glass_reapply_pending = False
            self._apply_theme(bool(getattr(self, "dark_mode", False)))
        QTimer.singleShot(0, again)

    def _apply_theme(self, dark: bool) -> None:
        if not getattr(self, "_glass_hooked", False):
            import glass
            glass.options_changed().connect(self._glass_options_changed)
            self._glass_hooked = True
        veil = self.appearance.begin_fade()
        self.dark_mode = dark
        name = "dark" if dark else "light"
        self.appearance.refresh_palettes()
        # Item 13: read the font scale on every call so a change made
        # in Settings → Appearance takes effect immediately (the
        # handler re-invokes this method). try/except is belt-and-
        # braces against a hand-edited settings file - validation
        # already coerces to 90/100/115/130, but this method is also
        # called from places (theme sync timer, system-mode auto-switch)
        # that don't go through validation.
        try:
            scale = float(self.settings.get("ui_font_scale", 100)) / 100.0
        except (TypeError, ValueError, OverflowError):
            scale = 1.0
        if not math.isfinite(scale) or scale <= 0:
            scale = 1.0
        qss = self.appearance.decorate(theme.apply_density(
            theme.build_stylesheet(name, scale),
            str(self.settings.get("ui_density", "comfortable")),
        ))
        if qss != getattr(self, "_applied_qss", None):
            QApplication.instance().setStyleSheet(qss)
            self._applied_qss = qss
        ui_kit.set_theme(name)
        self.appearance.apply_window(name)
        self.theme_btn.setText(("\u2600  " + tr("Light mode", "MainWindow")) if dark else ("\U0001f319  " + tr("Dark mode", "MainWindow")))
        # PART 2: layout direction. Applied here so every theme change
        # also re-syncs it; the setting itself is read via .get() because
        # __init__ calls _apply_theme before the Appearance widgets exist.
        try:
            direction = str(self.settings.get("ui_layout_direction", "auto") or "auto").lower()
            if direction == "rtl":
                QApplication.instance().setLayoutDirection(Qt.RightToLeft)
            elif direction == "ltr":
                QApplication.instance().setLayoutDirection(Qt.LeftToRight)
            else:
                QApplication.instance().setLayoutDirection(Qt.LayoutDirectionAuto)
        except Exception:  # noqa: BLE001
            pass
        self.appearance.end_fade(veil)

    def _toggle_theme(self) -> None:
        self.theme_mode = "manual"
        if self.follow_system_check.isChecked():
            self.follow_system_check.blockSignals(True)
            self.follow_system_check.setChecked(False)
            self.follow_system_check.blockSignals(False)
            self._theme_sync_timer.stop()
        self._apply_theme(not self.dark_mode)

    def _on_follow_system_toggled(self, checked: bool) -> None:
        """Follow-system checkbox handler. Sets theme_mode and starts
        or stops the periodic theme-sync timer.

        Called once from __init__ via _build_appearance_box's signal
        wiring, and again whenever the user clicks the checkbox in
        Settings → Appearance.

        When checked: switch to "system" mode and immediately sync
        once (which also starts the 30 s timer via
        _sync_theme_with_system). When unchecked: drop back to
        "manual" and stop the timer so we don't keep polling the OS.
        """
        self.theme_mode = "system" if checked else "manual"
        if checked:
            self._sync_theme_with_system()
        else:
            self._theme_sync_timer.stop()

    def _on_font_scale_changed(self, _index: int) -> None:
        """Item 13: rebuild the stylesheet at the new font scale.

        The stylesheet rebuild is cheap (a few dozen KB of QSS) and
        every widget is already on screen, so there's no flicker.
        Writing to self.settings (not just calling _apply_theme) is
        what makes the choice persist to disk on next autosave /
        closeEvent."""
        pct = self.font_scale_combo.currentData()
        if pct is None:
            return
        self.settings["ui_font_scale"] = int(pct)
        self._apply_theme(self.dark_mode)

    def _detect_system_dark_mode(self) -> bool:
        try:
            import platform
            system = platform.system()
            if system == "Windows":
                import winreg
                key = winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                )
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return value == 0
            if system == "Darwin":
                import subprocess
                result = subprocess.run(
                    ["defaults", "read", "-g", "AppleInterfaceStyle"],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=2,
                )
                return "dark" in result.stdout.lower()
            if system == "Linux":
                # GNOME 42+ / KDE 5.24+ expose a color-scheme hint.
                # gsettings covers GNOME (and KDE if the shim is
                # installed); kreadconfig6 is the KDE-native query.
                import subprocess
                try:
                    result = subprocess.run(
                        ["gsettings", "get",
                         "org.gnome.desktop.interface", "color-scheme"],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=2,
                    )
                    text = (result.stdout or "").lower()
                    if "dark" in text:
                        return True
                    if "light" in text or "default" in text:
                        return False
                except (OSError, subprocess.TimeoutExpired):
                    pass
                try:
                    result = subprocess.run(
                        ["kreadconfig6", "--group", "General",
                         "--key", "ColorScheme"],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=2,
                    )
                    return "dark" in (result.stdout or "").lower()
                except (OSError, subprocess.TimeoutExpired):
                    pass
        except Exception:
            pass
        return self.dark_mode

    def _sync_theme_with_system(self) -> None:
        if self.theme_mode == "system":
            # L18: only re-apply when the detected mode actually
            # changed. _apply_theme rebuilds the whole stylesheet
            # (~100 KB of QSS) and re-tints every icon; doing it every
            # 30 s even when nothing changed caused visible flicker on
            # some compositors and a periodic UI stall on machines
            # with large queues.
            new_dark = self._detect_system_dark_mode()
            if new_dark != self.dark_mode:
                self._apply_theme(new_dark)
        self._theme_sync_timer.start(30000)

    # ------------------------------------------------------------------
    # App-update check guard (H16)
    # ------------------------------------------------------------------

    def _maybe_auto_check_app_update(self) -> None:
        if not app_update_repo_configured():
            self.log(
                "App update check skipped: constants.APP_UPDATE_REPO is still "
                "the shipped placeholder. Set it to the real GitHub "
                "\"owner/repo\" before publishing a release."
            )
            return
        super()._maybe_auto_check_app_update()

    # ------------------------------------------------------------------
    # URL scanning (Phase 3: drives link cards)
    # ------------------------------------------------------------------

    def _schedule_scan(self) -> None:
        self._scan_timer.start(URL_SCAN_DEBOUNCE_MS)

    def _scan_urls(self) -> None:
        raw = self.url_text.toPlainText()
        self._expected_sha256 = checksums_from_text(raw)      # "link HASH" lines: checked after the file downloads
        from core import torrent as torrent_core
        torrent_links = torrent_core.torrent_links_from_text(raw)
        self._torrent_links_btn.setVisible(bool(torrent_links))
        if torrent_links:
            self._torrent_links_btn.setText(tr("Add {count} torrent link(s) to Torrents...", "MainWindow").format(count=len(torrent_links)))
        candidates = [c for c in self._extract_url_candidates(raw) if c not in torrent_links]
        urls = [url for url in candidates if self._url_allowed(url)]
        rejected = len(candidates) - len(urls)
        self._url_status_label.setText(
            tr("{count} URL(s) hidden by allow/block rules.", "MainWindow").format(count=rejected)
            if rejected else ""
        )

        for url in list(self.video_tabs.keys()):
            if url not in urls:
                self._remove_video_tab(url)

        for url in urls:
            if url not in self.video_tabs:
                self._add_video_tab(url)

        # Reorder cards to match the URL box order, then re-sync the
        # selection - the selected card may have been removed above.
        self._reorder_cards(urls)
        if self._selected_url not in self.video_tabs:
            self._selected_url = urls[0] if urls else None
        self._link_cards_frame.setVisible(bool(urls))
        self._on_selection_changed()
        self._update_add_all_button()

    def _add_video_tab(self, url: str) -> None:
        # The state-holder tab. Never parented, never added to a layout,
        # never shown - VideoTabWidget's own widgets are what main.py and
        # FormatDialog read from and write to, but they aren't painted.
        tab = VideoTabWidget(url)
        tab.quality_selected.connect(lambda u=url: self._on_quality_selected(u))
        self.video_tabs[url] = tab
        if self._pending_quality_preset:
            tab.apply_preset_format_selector(self._pending_quality_preset)

        # The visible summary card.
        card = LinkCard(url)
        card.clicked.connect(self._on_card_clicked)
        card.change_format_requested.connect(self._on_card_change_format)
        card.more_info_requested.connect(self._on_card_more_info)
        card.fix_requested.connect(self._on_card_fix)
        self._link_cards[url] = card
        self._link_cards_layout.addWidget(card)

        if self._selected_url is None:
            self._selected_url = url

        tab.set_checking()
        card.set_checking()
        self._checking_count += 1
        self._update_add_all_button()

        cached = self._url_cache.get(url)
        if cached is not None and (time.time() - cached[0]) < URL_CACHE_TTL_SECONDS:
            self._on_tab_check_complete(url, cached[1])
        else:
            cookie_opts = dict(self.options_panel.cookie_ydl_options())
            if self.options_panel.proxy():
                cookie_opts["proxy"] = self.options_panel.proxy()     # link checks go through the proxy too
            run_in_background(
                check_link_auto, url, cookie_opts,
                on_done=lambda result, u=url, t=tab: self._on_tab_check_complete(u, result, t),
                on_error=lambda err, u=url, t=tab: self._on_tab_check_complete(u, {"valid": False, "error": err}, t),
            )

    def _reorder_cards(self, urls: list) -> None:
        """Inserts each URL's card at its URL-box index, which Qt
        interprets as "move the widget" when the card is already in the
        layout. Result: card order always matches URL-box order."""
        for index, url in enumerate(urls):
            card = self._link_cards.get(url)
            if card is not None:
                self._link_cards_layout.insertWidget(index, card)

    def _remove_video_tab(self, url: str) -> None:
        tab = self.video_tabs.pop(url, None)
        if tab is not None:
            if tab.check_result is None:
                self._checking_count = max(0, self._checking_count - 1)
            tab.deleteLater()
        card = self._link_cards.pop(url, None)
        if card is not None:
            self._link_cards_layout.removeWidget(card)
            card.deleteLater()
        if self._selected_url == url:
            self._selected_url = None
        # Item 5: clear any per-URL banner that was showing for this
        # link. Without this, removing a link that produced a filter
        # warning leaves a stale banner claiming a filter is
        # unsatisfied for a link that's no longer in the box.
        self._dismiss_banner(f"filter_mismatch_{url}")
        # N1: the size-cap banners are per link too.
        self._dismiss_banner(f"size_cap_unavailable_{url}")
        self._dismiss_banner(f"size_cap_partial_{url}")
        self._forget_failed_check(url)
        self._sync_file_mode()
        self._update_add_all_button()

    def _forget_failed_check(self, url: str) -> None:
        """Drop `url` from the network-failure list and keep its banner true."""
        if url not in self._failed_check_urls:
            return
        self._failed_check_urls.discard(url)
        if not self._failed_check_urls:
            self._dismiss_banner("check_failed")
        elif "check_failed" in self._banners:
            self._banners["check_failed"].set_message(
                tr(
                    "{count} link check(s) failed due to a network problem.",
                    "MainWindow",
                ).format(count=len(self._failed_check_urls)),
                "error",
            )

    def _selected_tab(self) -> Optional[VideoTabWidget]:
        if self._selected_url is None:
            return None
        return self.video_tabs.get(self._selected_url)

    def _on_card_clicked(self, url: str) -> None:
        self._selected_url = url
        self._on_selection_changed()

    def _on_card_change_format(self, url: str) -> None:
        self._selected_url = url
        self._on_selection_changed()
        self._open_format_dialog()

    def _on_card_more_info(self, url: str) -> None:
        """Open the read-only Link Info dialog for this URL. Reads the
        live check_result off the tab so the dialog reflects whatever
        the latest check returned, not a stale snapshot from when the
        card was built."""
        tab = self.video_tabs.get(url)
        if tab is None or not tab.check_result:
            return
        from panels import LinkInfoDialog
        LinkInfoDialog(url, tab.check_result, self).exec()

    def _on_selection_changed(self) -> None:
        for url, card in self._link_cards.items():
            card.set_selected(url == self._selected_url)
        self._refresh_format_summary()
        if hasattr(self, "apply_to_all_btn"):
            self.apply_to_all_btn.setVisible(len(self._link_cards) > 1)
            tab = self._selected_tab()
            self.apply_to_all_btn.setEnabled(
                len(self._link_cards) > 1
                and bool(tab and tab.check_result and tab.check_result.get("valid"))
            )
        # Item 50: "Default for site" appears when a card is selected -
        # it needs a specific host to apply to, so it has no meaning in
        # the empty state.
        if hasattr(self, "set_site_default_btn"):
            self.set_site_default_btn.setVisible(self._selected_url is not None)
        self._enforce_file_mode_visibility()

    # ------------------------------------------------------------------
    # File mode: every link is a plain file (zip, iso, installer...)
    # ------------------------------------------------------------------

    def _links_are_all_files(self) -> Optional[bool]:
        """True when every checked link is a plain file, False when any is media (or there are none),
        None while a check is still running (so the window keeps whatever mode it is in)."""
        tabs = list(self.video_tabs.values())
        if not tabs:
            return False
        if any(tab.check_result is None for tab in tabs):
            return None
        valid = [tab.check_result for tab in tabs if tab.check_result.get("valid")]
        return bool(valid) and all(result.get("direct") for result in valid)

    def _sync_file_mode(self) -> None:
        wanted = self._links_are_all_files()
        if wanted is None or wanted == getattr(self, "_file_mode", False):
            self._enforce_file_mode_visibility()
            return
        self._file_mode = wanted
        self.options_panel.set_file_only(wanted)
        if not wanted:
            for widget in (self._download_as_label, self.media_type_combo):
                widget.setVisible(True)
            self._apply_ui_level(self.settings.get("ui_level"))
            self._on_selection_changed()
        else:
            self._enforce_file_mode_visibility()
        self._refresh_format_summary()

    def _enforce_file_mode_visibility(self) -> None:
        if not getattr(self, "_file_mode", False):
            return
        for widget in getattr(self, "_media_only_widgets", []):
            widget.setVisible(False)
        self._format_summary_label.setVisible(True)

    def _file_summary(self, result: dict) -> str:
        from core.utils import FILE_KIND_LABELS
        label = tr(FILE_KIND_LABELS.get(str(result.get("file_kind") or "other"), "File"), "MainWindow")
        size = result.get("size_bytes")
        return f"{label} · {format_size(size)}" if size else label

    # ------------------------------------------------------------------
    # Thumbnails (Phase 3)
    # ------------------------------------------------------------------

    def _maybe_fetch_thumbnail(self, url: str, info: dict) -> None:
        thumbnail_url = (info or {}).get("thumbnail")
        if not thumbnail_url:
            return
        # Already rendered (a re-check of the same URL) - re-apply and return.
        if url in self._thumbnail_cache:
            card = self._link_cards.get(url)
            if card is not None:
                card.set_thumbnail(self._thumbnail_cache[url])
            return
        # Already in flight - the eventual _on_thumbnail_ready will
        # update every card for this URL.
        if url in self._thumbnail_pending:
            return
        self._thumbnail_pending.add(url)
        proxy = self.options_panel.proxy()   # read on the GUI thread
        run_in_background(
            self._fetch_thumbnail_bytes, thumbnail_url, proxy,
            on_done=lambda data, u=url, ep=self._thumbnail_epoch: self._on_thumbnail_ready(u, data, ep),
        )

    _ENTRY_THUMB_JOBS = 4

    @staticmethod
    def _entry_thumbnail_url(entry: dict) -> str:
        """The picture address for one playlist entry: its own field, else the largest listed, else YouTube's by id."""
        entry = entry or {}
        url = entry.get("thumbnail")
        if not url:
            listed = [t for t in (entry.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
            if listed:
                url = listed[-1]["url"]
        if not url and entry.get("id") and "youtube" in str(entry.get("ie_key") or entry.get("extractor_key") or "").lower():
            url = f"https://i.ytimg.com/vi/{entry['id']}/mqdefault.jpg"
        return str(url or "")

    def _request_entry_thumbnail(self, video_url: str, entry: dict) -> None:
        """Playlist items are queued without ever being checked one by one, so their cards had no picture. Fetch a few
        at a time instead of one thread per entry."""
        thumb = self._entry_thumbnail_url(entry)
        if not thumb or video_url in self._thumbnail_cache or video_url in self._thumbnail_pending:
            return
        self.__dict__.setdefault("_entry_thumb_waiting", []).append((video_url, thumb))
        self._pump_entry_thumbnails()

    def _pump_entry_thumbnails(self) -> None:
        waiting = self.__dict__.setdefault("_entry_thumb_waiting", [])
        while waiting and self.__dict__.get("_entry_thumb_active", 0) < self._ENTRY_THUMB_JOBS:
            video_url, thumb = waiting.pop(0)
            if video_url in self._thumbnail_cache or video_url in self._thumbnail_pending:
                continue
            self._entry_thumb_active = self.__dict__.get("_entry_thumb_active", 0) + 1
            self._thumbnail_pending.add(video_url)
            proxy = self.options_panel.proxy()

            def done(data, u=video_url, ep=self._thumbnail_epoch):
                self._entry_thumb_active = max(0, self._entry_thumb_active - 1)
                self._on_thumbnail_ready(u, data, ep)
                self._pump_entry_thumbnails()

            run_in_background(self._fetch_thumbnail_bytes, thumb, proxy, on_done=done,
                              on_error=lambda _e, u=video_url: done(None, u))

    def _on_thumbnail_ready(self, url: str, data, epoch: Optional[int] = None) -> None:
        if epoch is not None and epoch != self._thumbnail_epoch:
            return
        self._thumbnail_pending.discard(url)
        if not data:
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(data):
            return
        # The cached pixmap is just the raw raster from the network -
        # no DPR tag here. The previous code set the pixmap's DPR from
        # the primary screen, which is what made the card render at
        # half size: the card scales to a *physical* target and reads
        # back physical .width()/.height(), but Qt's QPainter draws a
        # pixmap at its *logical* size (physical / DPR). The mismatch
        # put an 80x45 image in the top-left of a 160x90 slot on any
        # 2x display. DPR handling now lives entirely in the card,
        # which is the only thing that knows the target size and the
        # display it will actually be shown on.
        self._thumbnail_cache[url] = pixmap
        card = self._link_cards.get(url)
        if card is not None:
            card.set_thumbnail(pixmap)
        # Phase 4: if any queue card is using this URL, give it the image
        # too, so a video that finished checking after it was queued
        # still gets its thumbnail.
        queue_widget = getattr(self, "queue_widget", None)
        if queue_widget is not None:
            queue_widget.apply_thumbnail(url, pixmap)

    def _fetch_thumbnail_bytes(self, thumb_url: str,
                               proxy: str = "") -> Optional[bytes]:
        """Downloads a thumbnail image on a worker thread. Returns None
        on any failure (the card's placeholder then just stays in place
        - a missing thumbnail is never worth surfacing as an error).

        `proxy` is the string captured on the GUI thread by
        `_maybe_fetch_thumbnail`. This method must not read any Qt
        widget itself - it runs on a worker thread.

        Two defensive measures that used to be missing:

          * The URL must have an http/https scheme. Thumbnail URLs come
            from extractor metadata, which is attacker-influenced - a
            malicious playlist can supply any string in a "thumbnail"
            field. Passing a file:// URL to urlopen reads a local file
            and hands the bytes back to the caller, which then tries
            to decode them as a QPixmap. That's a file-disclosure
            primitive for whatever an extractor wanted to read, so the
            scheme is checked before the request goes out.

          * The request goes through the user's configured proxy when
            one is set. Before this, the thumbnail fetch silently
            bypassed the proxy entirely - the panel proxy was passed to
            yt-dlp for the download itself, but the thumbnail preview
            that fires before the download connected directly, telling
            every CDN the extractor named the user's real IP. The same
            is true of the redirect-preview path; see utils.
            expand_url_redirect."""
        from core.utils import _is_http_url, build_proxy_opener

        if not _is_http_url(thumb_url):
            return None
        import urllib.request
        try:
            request = urllib.request.Request(
                thumb_url, headers={"User-Agent": "Mozilla/5.0"},
            )
            opener = build_proxy_opener(proxy)
            with opener.open(request, timeout=8) as response:
                data = response.read(_MAX_THUMBNAIL_BYTES)
                return data or None
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------
    # Card lifecycle / status
    # ------------------------------------------------------------------

    def _refresh_card_for_url(self, url: str) -> None:
        """Re-renders a single card from the current state of its tab.
        Called after every check completion - a full rebuild would lose
        card selection and re-request thumbnails for every URL."""
        card = self._link_cards.get(url)
        tab = self.video_tabs.get(url)
        if card is None or tab is None:
            return
        if tab.check_result is None:
            card.set_checking()
            return
        if not tab.check_result.get("valid"):
            # Augment the raw yt-dlp error with a site-support hint
            # for the categories users can act on. The card's
            # meta_label wraps, so a two-paragraph error reads fine;
            # the hint is what turns "Unsupported URL" into "here's
            # why and here's where to check". Copy into a new dict
            # rather than mutating tab.check_result - other views
            # (LinkInfoDialog, FormatDialog) read the raw error for
            # their own display, and shouldn't show the augmented
            # text.
            result_for_card = dict(tab.check_result)
            raw_error = result_for_card.get("error", "")
            hint = site_support_hint(url, raw_error)
            if hint and raw_error:
                result_for_card["error"] = f"{raw_error}\n\n{hint}"
            card.set_result(result_for_card)
            return
        if tab.check_result.get("direct"):
            card.set_result(tab.check_result, self._file_summary(tab.check_result))
            return
        summary = format_summary_text(tab, self.options_panel)
        # PART 2: pre-download warnings surfaced on the card so a user
        # sees the problem before enqueueing. The current set is
        # (a) missing FFmpeg for a step the current options will need,
        # (b) the source is region-blocked per extractor metadata
        # (best-effort — most extractors don't expose this reliably),
        # (c) the link reports a live stream, which finalises only
        # after the stream ends.
        warnings: list = []
        from core.utils import find_ffmpeg
        if find_ffmpeg() is None and self._selection_needs_ffmpeg():
            warnings.append(tr("Missing FFmpeg — merge / embed steps will fail", "MainWindow"))
        live_status = str((tab.check_result.get("info") or {}).get("live_status") or "").lower()
        if live_status == "is_live":
            warnings.append(tr("Live stream — download completes only when the stream ends", "MainWindow"))
        card.set_result(tab.check_result, summary, warnings=warnings)
        info = tab.check_result.get("info") or {}
        self._maybe_fetch_thumbnail(url, info)

    def _check_user_constraints_after_check(self, url: str, result: dict) -> None:
        """Item 1 + item 5: after a link check finishes, warn the user
        if their current options can't be satisfied for this link.

        - Item 1: user has set a "max size (MB)" cap. If no format fits,
          show a warning banner. If some formats have unknown size, show
          an info banner noting that the cap may not be fully enforced.
        - Item 5: user has narrowed FPS/vcodec/acodec. If the filter
          matches nothing, log a warning so the user knows before they
          queue the download (yt-dlp would otherwise fall back silently).

        Only runs for single-video links; playlists are handled per-entry
        at enqueue time (the first-video sample in check_link_status
        isn't necessarily representative).
        """
        if not result.get("valid") or result.get("is_playlist"):
            return

        # Item 1: size cap.
        cap_mb = self.options_panel.max_size_mb()
        if cap_mb > 0:
            from core.utils import pick_format_under_size
            pick = pick_format_under_size(
                result.get("formats", []), cap_mb * 1024 * 1024,
            )
            if not pick["format_id"]:
                self._show_banner(
                    f"size_cap_unavailable_{url}", "warning",
                    tr(
                        "The size cap ({mb} MB) can't be met by any "
                        "format this video offers. The download will "
                        "exceed it.", "MainWindow",
                    ).format(mb=cap_mb),
                )
            elif not pick["cap_enforced"]:
                self._show_banner(
                    f"size_cap_partial_{url}", "info",
                    tr(
                        "Some formats don't report their size; the "
                        "{mb} MB cap may not be fully enforced.",
                        "MainWindow",
                    ).format(mb=cap_mb),
                )
            else:
                self._dismiss_banner(f"size_cap_unavailable_{url}")
                self._dismiss_banner(f"size_cap_partial_{url}")

        # Item 5: filter mismatch. Only meaningful in simple mode (in
        # advanced mode the user picks an exact format_id so the filters
        # don't apply).
        if self.options_panel.advanced_formats():
            return
        tab = self.video_tabs.get(url)
        if tab is None or not tab.has_friendly_filters():
            return
        fps, vcodec, acodec = tab.friendly_filters()
        formats = result.get("formats", [])
        from core.utils import (
            available_fps_values, available_vcodec_labels, available_acodec_labels,
        )
        # Each check produces a short user-facing label for the banner.
        # Unlike the previous log-only version, a mismatch now surfaces
        # in the same banner host that the size-cap warning uses, so a
        # user who never opens the Developer console still sees it.
        mismatches = []
        if fps and fps not in available_fps_values(formats):
            mismatches.append(tr("{fps} FPS", "MainWindow").format(fps=fps))
        if vcodec and vcodec not in available_vcodec_labels(formats):
            mismatches.append(tr("{codec} codec", "MainWindow").format(codec=vcodec))
        if acodec and acodec not in available_acodec_labels(formats):
            mismatches.append(
                tr("{codec} audio codec", "MainWindow").format(codec=acodec)
            )
        banner_id = f"filter_mismatch_{url}"
        if mismatches:
            # Dismiss-first so a re-check on a different URL gets a
            # fresh banner with the new per-URL action closure -
            # Banner.set_message only updates the text, not the action.
            self._dismiss_banner(banner_id)
            self._show_banner(
                banner_id, "warning",
                tr(
                    "The filter(s) {filters} match no format this link "
                    "offers. yt-dlp will fall back to the best available "
                    "format instead.",
                    "MainWindow",
                ).format(filters=", ".join(mismatches)),
                tr("Reset to Any", "MainWindow"),
                lambda u=url: self._reset_tab_filters(u),
            )
            self.log(
                f"Filter mismatch for {url}: {', '.join(mismatches)}"
            )
        else:
            self._dismiss_banner(banner_id)

    def _reset_tab_filters(self, url: str) -> None:
        """Reset FPS/vcodec/acodec filters to "Any" on the given tab.

        Called from the filter-mismatch banner's "Reset to Any" action
        after a user narrowed one of these filters to a value no format
        for the link offers. Without this, yt-dlp silently falls back
        to ``best`` (the ``<=?`` clause makes yt-dlp treat the missing
        field as "unknown, passes"), which looks like the filter was
        ignored — the user needs an explicit way to drop the dead
        filter, not just a warning that it won't match."""
        tab = self.video_tabs.get(url)
        if tab is None:
            return
        any_label = tr("Any", "VideoTab")
        for combo in (tab.fps_combo, tab.vcodec_combo, tab.acodec_combo):
            combo.blockSignals(True)
            combo.setCurrentText(any_label)
            combo.blockSignals(False)
        tab.update_size_estimate(
            self.options_panel.media_type(),
            self.options_panel.advanced_formats(),
        )
        self._refresh_card_for_url(url)
        self._dismiss_banner(f"filter_mismatch_{url}")
        self.log(f"Reset format filters to Any for {url}")

    def _refresh_format_summary(self) -> None:
        self._sync_simple_picker()
        tab = self._selected_tab()
        if tab is None:
            self._format_summary_label.setText(
                tr("Add a link to choose its format", "MainWindow")
            )
            return
        result = tab.check_result or {}
        if result.get("valid") and result.get("direct"):
            self._format_summary_label.setText(
                tr("Saved as it is: {summary}", "MainWindow").format(summary=self._file_summary(result)))
            return
        self._format_summary_label.setText(
            tr("Selected: {summary}", "MainWindow").format(
                summary=format_summary_text(tab, self.options_panel),
            )
        )

# ------------------------------------------------------------------
    # Command palette and raw yt-dlp options (Part 6)
    # ------------------------------------------------------------------

    def _build_commands(self) -> list:
        Command = command_search.Command
        nav = tr("Go to", "MainWindow")
        commands = [
            Command(f"go.{name}", f"{nav} {tr(label, 'MainWindow')}", tr("Navigate", "MainWindow"),
                    (name,), f"Ctrl+{index}", icon_name,
                    lambda n=name: self._show_page(n))
            for index, (name, icon_name, label) in enumerate(_NAV_ITEMS, 1)
        ]
        commands += [
            Command("url.focus", tr("Paste or type a link", "MainWindow"), tr("Download", "MainWindow"),
                    ("add", "url", "new"), "Ctrl+N", "link",
                    lambda: (self._show_page("download"), self._focus_url_box())),
            Command("url.clear", tr("Clear all links", "MainWindow"), tr("Download", "MainWindow"),
                    ("remove", "reset"), "", "trash-2", self._clear_urls),
            Command("level.simple", tr("Use the Simple download screen", "MainWindow"),
                    tr("Interface", "MainWindow"), ("easy", "basic"), "", "sparkles",
                    lambda: self.level_switch.setValue("simple"),
                    lambda: self.level_switch.value() != "simple"),
            Command("level.advanced", tr("Use the Advanced download screen", "MainWindow"),
                    tr("Interface", "MainWindow"), ("power", "expert", "profile"), "", "sliders-horizontal",
                    lambda: self.level_switch.setValue("advanced"),
                    lambda: self.level_switch.value() != "advanced"),
            Command("options.advanced", tr("Advanced options...", "MainWindow"),
                    tr("Download", "MainWindow"), ("settings", "format", "subtitles"), "", "settings",
                    self._open_advanced_options),
            Command("settings.search", tr("Search settings", "MainWindow"),
                    tr("Settings", "MainWindow"), ("find", "option", "preferences"), "", "search",
                    self._focus_settings_search),
            Command("subscriptions.open", tr("Subscriptions...", "MainWindow"),
                    tr("Download", "MainWindow"), ("channel", "playlist", "watch", "new videos", "follow"), "", "bell",
                    self._open_subscriptions),
            Command("library.open", tr("Open the Library (thumbnail grid)", "MainWindow"),
                    tr("History", "MainWindow"), ("thumbnails", "grid", "browse", "downloads", "favourites", "tags"), "", "folder-open",
                    self._open_library_view),
            Command("library.storage", tr("Storage and clean-up...", "MainWindow"),
                    tr("History", "MainWindow"), ("disk", "space", "largest", "delete"), "", "folder-open",
                    lambda: (self._show_page("history"), self.history_widget._show_storage())),
            Command("library.check", tr("Check a folder for damaged files...", "MainWindow"),
                    tr("History", "MainWindow"), ("integrity", "verify", "corrupt", "truncated"), "", "folder-open",
                    lambda: (self._show_page("history"), self.history_widget._check_folder())),
            Command("raw.options", tr("Raw yt-dlp options...", "MainWindow"),
                    tr("Power", "MainWindow"), ("flags", "cli", "command line", "arguments"), "", "terminal",
                    self._open_raw_options),
            Command("kit.toggle", tr("Switch light / dark theme", "MainWindow"),
                    tr("Appearance", "MainWindow"), ("dark mode", "light mode", "theme"), "", "moon",
                    self._toggle_theme),
            Command("appearance", tr("Colour and effects...", "MainWindow"), tr("Appearance", "MainWindow"),
                    ("accent", "mica", "acrylic", "color", "colour", "wallpaper", "material"), "", "palette",
                    self._open_appearance_dialog),
            Command("deps.check", tr("Check dependencies", "MainWindow"), tr("Tools", "MainWindow"),
                    ("ffmpeg", "yt-dlp", "update"), "F5", "stethoscope",
                    self._manual_dependency_check),
            Command("shortcuts", tr("Keyboard shortcuts", "MainWindow"), tr("Help", "MainWindow"),
                    ("keys", "hotkeys", "help"), "F1", "keyboard",
                    lambda: show_shortcuts_dialog(self)),
        ]
        return commands


    def _open_appearance_dialog(self) -> None:
        AppearanceDialog(self.appearance, self).exec()

    def _open_raw_options(self) -> None:
        dialog = RawOptionsDialog(self.settings.get("raw_ydl_options", ""), self)
        if not dialog.exec():
            return
        text = dialog.text().strip()
        self.settings["raw_ydl_options"] = text
        raw_options.set_active(text)
        self.log(
            "Raw yt-dlp options cleared." if not text
            else f"Raw yt-dlp options saved ({raw_options.active().count} applied)."
        )

    # ------------------------------------------------------------------
    # Simple / Advanced level and the Simple format picker (Part 5)
    # ------------------------------------------------------------------

    def _apply_ui_level(self, level) -> None:
        level = format_choice.normalize_ui_level(level)
        self.settings["ui_level"] = level
        simple = level == "simple"
        for widget in getattr(self, "_advanced_only_widgets", []):
            widget.setVisible(not simple)
        self.simple_picker.setVisible(simple)
        if hasattr(self, "level_switch"):
            self.level_switch.setValue(level, emit=False)
        self._enforce_file_mode_visibility()

    def _on_ui_level_changed(self, level) -> None:
        self._apply_ui_level(level)
        self._sync_simple_picker()

    def _sync_simple_picker(self) -> None:
        picker = getattr(self, "simple_picker", None)
        if picker is None or getattr(self, "_simple_syncing", False):
            return
        tab = self._selected_tab()
        result = tab.check_result if tab is not None else None
        if not (result and result.get("valid")):
            picker.clear()
        elif self.options_panel.media_type() == "audio":
            picker.set_unavailable(tr("Audio only: the best audio quality is used.", "MainWindow"))
        elif self.options_panel.advanced_formats() or tab.preset_format_selector:
            picker.set_unavailable(tr(
                "A custom format is active. Switch to Advanced to change it.", "MainWindow"))
        else:
            picker.set_state(
                result.get("formats") or [], tab.quality_combo.currentText() or "Best",
                self.options_panel.container(),
            )

    def _on_simple_quality(self, quality: str) -> None:
        tab = self._selected_tab()
        if tab is None:
            return
        self._simple_syncing = True
        try:
            if tab.quality_combo.findText(quality) >= 0:
                tab.quality_combo.setCurrentText(quality)
            self._refresh_card_for_url(self._selected_url)
        finally:
            self._simple_syncing = False
        self._refresh_format_summary()

    def _on_simple_container(self, container: str) -> None:
        self._simple_syncing = True
        try:
            self.options_panel.container_combo.setCurrentText(container)
        finally:
            self._simple_syncing = False
        self._refresh_format_summary()

    def _on_tab_check_complete(self, url: str, result: dict, expected_tab=None) -> None:
        if self._sub_auto_queue:
            QTimer.singleShot(0, self._maybe_auto_queue_subscription)
        tab = self.video_tabs.get(url)
        if tab is None or (expected_tab is not None and tab is not expected_tab):
            # N11: the link was removed (or removed and re-added) while this
            # check ran; its result belongs to a tab that no longer exists.
            # _remove_video_tab already took it out of the checking count.
            self._update_add_all_button()
            return
        self._checking_count = max(0, self._checking_count - 1)

        # N3: only successful checks are cached. A failed one (login
        # required, region block) must be re-run after the user changes
        # cookies or logs in, not served from cache for ten minutes.
        if result.get("valid"):
            self._url_cache[url] = (time.time(), result)
            self._forget_failed_check(url)
        tab.set_result(result)
        self._sync_file_mode()

        if not result.get("valid"):
            self.log(f"Check failed: {url} - {result.get('error', '')}")
            self._refresh_card_for_url(url)
            self._update_add_all_button()
            category = categorize_error(result.get("error", "")).get("category")

            # Phase 6: a network failure is the one class of error the
            # user can usually fix and re-try immediately, so it earns a
            # persistent banner with a Retry action instead of a toast
            # that vanishes before they can act on it.
            if category in ("network", "timeout"):
                self._failed_check_urls.add(url)
                self._show_banner(
                    "check_failed", "error",
                    tr(
                        "{count} link check(s) failed due to a network problem.",
                        "MainWindow",
                    ).format(count=len(self._failed_check_urls)),
                    tr("Retry", "MainWindow"),
                    self._retry_failed_checks,
                )
            elif category == "unsupported":
                # Site-support diagnostic: yt-dlp has no suitable
                # extractor for this URL. The banner's "View supported
                # sites" action opens the extractor list pre-filtered
                # to the failing host, so the user can immediately
                # see whether (a) the site isn't supported at all, or
                # (b) they pasted a URL shape the site's extractor
                # doesn't match (e.g. a search page rather than a
                # video page).
                try:
                    from urllib.parse import urlparse as _urlparse
                    host = (_urlparse(url).hostname or "").lower()
                except (ValueError, AttributeError):
                    host = ""
                if host.startswith("www."):
                    host = host[4:]
                self._show_banner(
                    "unsupported_url", "warning",
                    tr(
                        "yt-dlp couldn't find an extractor for "
                        "{host_or_url}. The URL may be to a page "
                        "yt-dlp doesn't handle, or the site isn't "
                        "supported at all.", "MainWindow",
                    ).format(host_or_url=host or url),
                    tr("View supported sites", "MainWindow"),
                    lambda h=host: self._open_supported_sites(h),
                )
            elif category in ("login", "age_restricted"):
                # Both classes are cookie-fixable; show a distinct
                # message for each so the user knows whether they need
                # to log in or specifically prove their age.
                #
                # #9: the previous action opened the *manage* dialog,
                # which requires the user to already have a cookie file
                # or browser source. The direct fix is the in-app login
                # browser: click, log in, save the session as a
                # profile. Falls back to "Manage cookie profiles" when
                # QtWebEngine isn't installed.
                if category == "age_restricted":
                    message = tr(
                        "This content requires age verification. Log "
                        "into the site (or save cookies from a browser "
                        "where you're already age-verified) and pick "
                        "the resulting profile in Advanced options "
                        "\u2192 Authentication.", "MainWindow",
                    )
                    banner_id = "age_restricted"
                else:
                    message = tr(
                        "This link needs a login. Log in to the site "
                        "(or save cookies from a browser where you're "
                        "already signed in) and pick the resulting "
                        "profile in Advanced options \u2192 "
                        "Authentication.", "MainWindow",
                    )
                    banner_id = "login_required"
                from dialogs import webengine_available
                if webengine_available():
                    action_text = tr("Log in & save cookies", "MainWindow")
                    action = self._open_login_browser
                else:
                    action_text = tr("Manage cookie profiles", "MainWindow")
                    action = self._open_cookie_profiles_dialog
                self._show_banner(banner_id, "warning", message,
                                  action_text, action)
            elif category == "extraction":
                self._show_banner(
                    "extraction_failed", "warning",
                    tr(
                        "yt-dlp couldn't parse this page. The site may "
                        "have changed since your yt-dlp was last updated.",
                        "MainWindow",
                    ),
                    tr("Update yt-dlp", "MainWindow"),
                    lambda: self._check_ytdlp_update(silent=False),
                )
            elif category == "drm":
                self._show_banner(
                    "drm_protected", "warning",
                    tr(
                        "This content is DRM-protected, which yt-dlp "
                        "can't download. Try a different source.",
                        "MainWindow",
                    ),
                    tr("Open page in browser", "MainWindow"),
                    lambda u=url: self._open_url_in_browser(u),
                )
            elif category == "expired_url":
                # Dismiss first so a re-trigger on another URL installs
                # a fresh per-URL action closure (see the filter-mismatch
                # banner for the same reasoning).
                self._dismiss_banner("expired_url")
                self._show_banner(
                    "expired_url", "warning",
                    tr(
                        "This link's signed URL has expired. Re-check "
                        "it to fetch a fresh signed URL.", "MainWindow",
                    ),
                    tr("Re-check link", "MainWindow"),
                    lambda u=url: self._recheck_url(u),
                )
            elif category == "rate_limit":
                self._show_banner(
                    "rate_limit", "warning",
                    tr(
                        "The server is rate-limiting requests. Wait a "
                        "few minutes before retrying, or open network "
                        "options to lower the parallelism.", "MainWindow",
                    ),
                    tr("Open network options", "MainWindow"),
                    lambda: self._open_advanced_options("Network"),
                )
            elif category == "region":
                self._show_banner(
                    "region_blocked", "warning",
                    tr(
                        "This content is blocked in your region. A VPN "
                        "or proxy may help.", "MainWindow",
                    ),
                    tr("Open network options", "MainWindow"),
                    lambda: self._open_advanced_options("Network"),
                )
            return

        tab.refresh_quality_options(
            self.options_panel.media_type(),
            self.options_panel.advanced_formats(),
            self.options_panel.preferred_quality(),
        )
        saved_settings = self._pending_history_settings.pop(url, None)
        if saved_settings:
            self._restore_history_tab_settings(tab, saved_settings)
        self.log(f"Checked: {result['info'].get('title', url)}")
        self._refresh_card_for_url(url)
        if url == self._selected_url:
            self._refresh_format_summary()
        self._update_add_all_button()
        # Item 1 + item 5: actionable diagnostics right after the check
        # completes, so a user who set a size cap or a specific
        # FPS/codec filter finds out immediately when the check proves
        # it can't be satisfied.
        self._check_user_constraints_after_check(url, result)

    def _restore_history_tab_settings(self, tab: VideoTabWidget, settings: dict) -> None:
        tab.apply_preset_format_selector(settings.get("selector") or None)
        tab.video_bitrate_limit = settings.get("video_bitrate_limit")
        for combo, key in (
            (tab.fps_combo, "fps"),
            (tab.vcodec_combo, "vcodec"),
            (tab.acodec_combo, "acodec"),
        ):
            value = settings.get(key)
            if value is not None:
                combo.setCurrentText(str(value))
        quality = settings.get("quality")
        if quality and tab.quality_combo.findText(quality) >= 0:
            tab.quality_combo.setCurrentText(quality)
        tab.update_size_estimate(
            self.options_panel.media_type(), self.options_panel.advanced_formats(),
        )

    def _on_media_type_choice_changed(self, _index: int) -> None:
        media_type = self.media_type_combo.currentData()
        self.options_panel.video_radio.setChecked(media_type == "video")
        self.options_panel.audio_radio.setChecked(media_type == "audio")
        # M24.4: a video-only format selector left over from a previous
        # preset would otherwise ride along onto newly added audio tabs
        # (harmless at the yt-dlp layer — build_media_options ignores
        # format_selector_override for audio — but visible in state and
        # reapplied if the user flips back to video, silently overriding
        # whatever quality they had since picked by hand).
        #
        # Only clear tabs whose selector matches the preset's, so an
        # explicitly-picked FormatDialog selector survives.
        if media_type == "audio" and self._pending_quality_preset:
            preset_selector = self._pending_quality_preset
            self._pending_quality_preset = None
            for tab in self.video_tabs.values():
                if tab.preset_format_selector == preset_selector:
                    tab.apply_preset_format_selector(None)

    def _on_download_preset_changed(self, _index: int) -> None:
        preset = self.download_preset_combo.currentData() or ""
        if preset.startswith("custom:"):
            profile_id = preset.split(":", 1)[1]
            self.settings["download_profile_id"] = profile_id
            self._apply_download_profile(profile_id)
            return
        # Item 49: built-in profiles share the apply path with user
        # profiles; the id prefix routes _apply_download_profile to
        # BUILTIN_DOWNLOAD_PROFILES.
        if preset.startswith("builtin:"):
            builtin_id = preset.split(":", 1)[1]
            self.settings["download_profile_id"] = ""
            self._apply_download_profile(f"builtin:{builtin_id}")
            return

        self.settings["download_profile_id"] = ""
        # M24.3: only flip the media-type combo when the *preset itself*
        # implies a type. Picking "Recommended" (data="") used to force
        # Video and silently undo a user's Audio selection; picking any
        # video preset used to do the same. If the user is on Audio and
        # wants no preset, they should stay on Audio.
        if preset == "Audio only":
            self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("audio"))
        elif preset:
            self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("video"))

        self.options_panel.quality_preset_combo.setCurrentText(preset)
        if not preset:
            self._pending_quality_preset = None
            for tab in self.video_tabs.values():
                tab.apply_preset_format_selector(None)
            self._refresh_all_quality_options()

    def _refresh_download_profile_combo(self) -> None:
        current = self.download_preset_combo.currentData() if hasattr(self, "download_preset_combo") else ""
        saved_id = self.settings.get("download_profile_id", "")
        profiles = load_download_profiles()
        # Item 49: built-in profiles (only "archive" today) are shown
        # at the top of the "custom profiles" section so users see
        # them without a separate UI. The "builtin:" prefix tells
        # _apply_download_profile where to load from.
        from core.base import BUILTIN_DOWNLOAD_PROFILES

        self.download_preset_combo.blockSignals(True)
        self.download_preset_combo.clear()
        self.download_preset_combo.addItem(tr("Recommended", "MainWindow"), "")
        for preset in QUALITY_PRESETS:
            self.download_preset_combo.addItem(preset, preset)
        for bid, bprofile in BUILTIN_DOWNLOAD_PROFILES.items():
            self.download_preset_combo.addItem(
                bprofile["name"], f"builtin:{bid}",
            )
        for profile in profiles:
            self.download_preset_combo.addItem(profile["name"], f"custom:{profile['id']}")
        wanted = current if self.download_preset_combo.findData(current) >= 0 else (
            f"custom:{saved_id}" if saved_id else ""
        )
        self.download_preset_combo.setCurrentIndex(max(0, self.download_preset_combo.findData(wanted)))
        self.download_preset_combo.blockSignals(False)

    def _save_download_profile(self) -> None:
        selected = self.download_preset_combo.currentData() or ""
        existing = next(
            (profile for profile in load_download_profiles() if f"custom:{profile['id']}" == selected),
            None,
        )
        name, ok = QInputDialog.getText(
            self, tr("Save Download Profile", "MainWindow"),
            tr("Profile name:", "MainWindow"), text=existing["name"] if existing else "",
        )
        name = name.strip()
        if not ok or not name:
            return

        profiles = load_download_profiles()
        same_name = next((p for p in profiles if p["name"].casefold() == name.casefold()), None)
        if same_name and (existing is None or same_name["id"] != existing["id"]):
            answer = QMessageBox.question(
                self, tr("Replace Profile", "MainWindow"),
                tr("A profile named '{name}' already exists. Replace it?", "MainWindow").format(name=name),
            )
            if answer != QMessageBox.Yes:
                return
            existing = same_name

        settings = self.options_panel.current_settings_dict()
        settings["folder"] = self.folder_edit.text()
        tab = self._selected_tab()
        format_intent = {key: "" for key in ("quality", "height", "bitrate", "vbr", "selector", "fps", "vcodec", "acodec", "format_id")}
        if tab is not None:
            format_intent["quality"] = tab.quality_combo.currentText()
            format_intent["selector"] = tab.preset_format_selector or ""
            fps, vcodec, acodec = tab.friendly_filters()
            format_intent.update({"fps": str(fps or ""), "vcodec": vcodec or "", "acodec": acodec or ""})
            if self.options_panel.media_type() == "video":
                video_info = tab.video_format_map.get(tab.quality_combo.currentText()) or {}
                format_intent["height"] = str(video_info.get("height") or "")
                format_intent["format_id"] = str(video_info.get("format_id") or "")
                format_intent["vbr"] = str(tab.video_bitrate_limit or "")
            else:
                format_id = tab.audio_format_map.get(tab.quality_combo.currentText())
                audio_info = next(
                    (item for item in (tab.check_result or {}).get("audio_formats", [])
                     if item.get("format_id") == format_id),
                    {},
                )
                format_intent["bitrate"] = str(audio_info.get("abr") or "")

        profile = {
            "id": existing["id"] if existing else uuid.uuid4().hex[:12],
            "name": name,
            "settings": settings,
            "destination": self.folder_edit.text(),
            "quick_preset": self.options_panel.quality_preset_combo.currentText(),
            "format": format_intent,
        }
        profiles = [p for p in profiles if p["id"] != profile["id"]]
        profiles.append(profile)
        if not save_download_profiles(profiles):
            QMessageBox.warning(self, tr("Save Profile", "MainWindow"), tr("Could not save the profile.", "MainWindow"))
            return
        self._refresh_download_profile_combo()
        self.download_preset_combo.setCurrentIndex(self.download_preset_combo.findData(f"custom:{profile['id']}"))

    def _manage_download_profiles(self) -> None:
        from dialogs import DownloadProfilesDialog
        DownloadProfilesDialog(self).exec()
        selected = self.download_preset_combo.currentData() or ""
        self._refresh_download_profile_combo()
        if selected.startswith("custom:") and self.download_preset_combo.findData(selected) < 0:
            self.download_preset_combo.setCurrentIndex(0)

    def _apply_download_profile(self, profile_id: str) -> None:
        # Item 49: accept a "builtin:<id>" prefix for shipped profiles.
        if profile_id.startswith("builtin:"):
            from core.base import BUILTIN_DOWNLOAD_PROFILES
            profile = BUILTIN_DOWNLOAD_PROFILES.get(
                profile_id.split(":", 1)[1],
            )
        else:
            profile = next(
                (p for p in load_download_profiles() if p["id"] == profile_id),
                None,
            )
        if profile is None:
            self._refresh_download_profile_combo()
            return

        # Map legacy preset names ("4K HDR") to their current form
        # ("4K") before using the value anywhere. Profiles saved under
        # the old name still carry it, and without this normalization
        # the combo's setCurrentText would silently no-op (the item no
        # longer exists in the combo) and QUALITY_PRESET_MAP.get would
        # return None, dropping the selector and reverting the profile
        # to "Recommended". See constants.LEGACY_QUALITY_PRESET_ALIASES.
        quick_preset = normalize_quality_preset(profile.get("quick_preset", ""))
        self.options_panel.apply_settings(profile["settings"])
        self.media_type_combo.setCurrentIndex(
            self.media_type_combo.findData(self.options_panel.media_type())
        )
        self.folder_edit.setText(profile.get("destination") or profile["settings"].get("folder", ""))
        self.options_panel.quality_preset_combo.setCurrentText(quick_preset)
        format_intent = profile.get("format", {})
        selector = format_intent.get("selector") or QUALITY_PRESET_MAP.get(quick_preset)
        if quick_preset == "Audio only":
            selector = None
        self._pending_quality_preset = selector
        media_type = self.options_panel.media_type()
        advanced = self.options_panel.advanced_formats()

        for url, tab in self.video_tabs.items():
            if not tab.check_result or not tab.check_result.get("valid"):
                tab.apply_preset_format_selector(selector)
                tab.video_bitrate_limit = int(format_intent["vbr"]) if _ascii_digits(format_intent.get("vbr", "")) else None
                continue
            tab.apply_preset_format_selector(selector)
            tab.video_bitrate_limit = int(format_intent["vbr"]) if _ascii_digits(format_intent.get("vbr", "")) else None
            quality = format_intent.get("quality", "")
            if media_type == "video":
                if advanced and tab.video_format_map:
                    format_id = format_intent.get("format_id", "")
                    label = next(
                        (name for name, info in tab.video_format_map.items() if info.get("format_id") == format_id),
                        None,
                    )
                    height = int(format_intent["height"]) if _ascii_digits(format_intent.get("height", "")) else None
                    if label:
                        tab.quality_combo.setCurrentText(label)
                    elif height:
                        label = min(
                            tab.video_format_map,
                            key=lambda name: abs((tab.video_format_map[name].get("height") or 0) - height),
                        )
                        tab.quality_combo.setCurrentText(label)
                else:
                    if quality not in [tab.quality_combo.itemText(i) for i in range(tab.quality_combo.count())]:
                        height = format_intent.get("height", "")
                        quality = f"{height}p" if height else self.options_panel.preferred_quality()
                    tab.apply_preferred_quality("video", False, quality)
                for combo, key in ((tab.fps_combo, "fps"), (tab.vcodec_combo, "vcodec"), (tab.acodec_combo, "acodec")):
                    index = combo.findText(format_intent.get(key, ""))
                    if index >= 0:
                        combo.setCurrentIndex(index)
            else:
                try:
                    wanted_bitrate = float(format_intent.get("bitrate") or 0)
                    if not math.isfinite(wanted_bitrate):
                        wanted_bitrate = 0.0
                except (TypeError, ValueError, OverflowError):     # hand-edited / imported profile
                    wanted_bitrate = 0.0
                audio_formats = tab.check_result.get("audio_formats", [])
                if wanted_bitrate and audio_formats:
                    nearest = min(audio_formats, key=lambda item: abs((item.get("abr") or 0) - wanted_bitrate))
                    label = next((name for name, fid in tab.audio_format_map.items() if fid == nearest.get("format_id")), None)
                    if label:
                        tab.quality_combo.setCurrentText(label)
            tab.update_size_estimate(media_type, advanced)
            self._refresh_card_for_url(url)

        self._refresh_all_quality_options()


    def _open_format_dialog(self) -> None:
        tab = self._selected_tab()
        if tab is None:
            QMessageBox.information(
                self, tr("Format", "MainWindow"),
                tr("Select a link card first.", "MainWindow"),
            )
            return
        dlg = FormatDialog(tab, self.options_panel, self)
        if dlg.exec():
            self._refresh_all_quality_options()
            self._refresh_format_summary()
            if self._selected_url:
                self._refresh_card_for_url(self._selected_url)

    def _update_add_all_button(self) -> None:
        self._refresh_format_summary()
        total = len(self.video_tabs)
        if self._checking_count > 0:
            done = max(0, total - self._checking_count)
            self.add_all_btn.set_icon_name(None)
            self.add_all_btn.setText(
                tr("Checking links... ({done}/{total})", "MainWindow").format(done=done, total=total)
            )
            self.add_all_btn.setEnabled(False)
            self._sticky_summary.setText(
                tr("Checking {checking} of {total} link(s)...", "MainWindow").format(
                    checking=self._checking_count, total=total,
                )
            )
            return
        if total == 0:
            self.add_all_btn.set_icon_name("download")
            self.add_all_btn.setText(tr("Download", "MainWindow"))
            self.add_all_btn.setEnabled(False)
            self._sticky_summary.setText("")
            return
        valid_count = sum(
            1 for t in self.video_tabs.values() if t.check_result and t.check_result.get("valid")
        )
        if valid_count == 0:
            self.add_all_btn.set_icon_name("download")
            self.add_all_btn.setText(tr("Download", "MainWindow"))
            self.add_all_btn.setEnabled(False)
            self._sticky_summary.setText(tr("No valid links.", "MainWindow"))
        else:
            label = (
                tr("Download ({count} video)", "MainWindow") if valid_count == 1
                else tr("Download ({count} videos)", "MainWindow")
            )
            self.add_all_btn.set_icon_name("download")
            self.add_all_btn.setText(label.format(count=valid_count))
            self.add_all_btn.setEnabled(True)
            self._sticky_summary.setText(
                tr("{count} link(s) ready.", "MainWindow").format(count=valid_count)
            )

    def _retry_failed_checks(self) -> None:
        """Drops the cached failure for each failed URL so _scan_urls
        will actually re-run the check instead of hitting the cache,
        then clears the banner.

        Also removes each failed URL's tab/card first. _scan_urls only
        creates a tab for URLs not already in video_tabs (see its
        `if url not in self.video_tabs: self._add_video_tab(url)`
        loop), and a failed check leaves the tab in place in the
        invalid state - so without this, "Retry" would clear the cache,
        call _scan_urls, and dispatch nothing, because the existing
        (failed) tab would be reused as-is. Popping the tab forces
        _scan_urls to re-add it, which is what actually triggers the
        background check."""
        for url in list(self._failed_check_urls):
            self._url_cache.pop(url, None)
            self._remove_video_tab(url)
        self._failed_check_urls.clear()
        self._dismiss_banner("check_failed")
        self._scan_urls()

    def _recheck_url(self, url: str) -> None:
        """Force a fresh link check for `url`, bypassing the cache.

        Wired to the "expired_url" banner's "Re-check link" action: a
        signed URL whose token has expired needs a fresh extraction,
        which the cached ``check_result`` won't provide. Removing the
        tab first is required for the same reason documented on
        ``_retry_failed_checks`` — ``_scan_urls`` only dispatches a
        fresh check for URLs *not* already present in ``video_tabs``,
        so a stale failed tab would otherwise be reused."""
        self._url_cache.pop(url, None)
        self._remove_video_tab(url)
        self._dismiss_banner("expired_url")
        self._scan_urls()

    def _on_quality_selected(self, url: str) -> None:
        tab = self.video_tabs.get(url)
        if tab is not None:
            # L6: any manual change to the quality / fps / codec combos
            # means the user no longer wants whatever preset was active.
            # Two problems if we don't clear it:
            #  1. The preset combo keeps showing "1080p H.264" while the
            #     tab's actual quality is different.
            #  2. Worse: `preset_format_selector` still holds the
            #     preset's full selector, and build_media_options uses
            #     it in preference to the quality combo — so the manual
            #     change was silently ignored at download time.
            if tab.preset_format_selector is not None:
                tab.apply_preset_format_selector(None)
            # N2: links added after this must not pick up the old preset.
            self._pending_quality_preset = None
            # Clear the combo (blockSignals to avoid re-entering the
            # preset-applied path via currentTextChanged). This is the
            # "no preset is currently active" signal.
            if self.options_panel.quality_preset_combo.currentText():
                self.options_panel.quality_preset_combo.blockSignals(True)
                self.options_panel.quality_preset_combo.setCurrentIndex(0)
                self.options_panel.quality_preset_combo.blockSignals(False)
            tab.update_size_estimate(self.options_panel.media_type(), self.options_panel.advanced_formats())

    # ------------------------------------------------------------------
    # Options-panel-driven refresh across all tabs
    # ------------------------------------------------------------------

    def _refresh_all_quality_options(self) -> None:
        for url, tab in self.video_tabs.items():
            tab.refresh_quality_options(
                self.options_panel.media_type(),
                self.options_panel.advanced_formats(),
                self.options_panel.preferred_quality(),
            )
            self._refresh_card_for_url(url)
        self._refresh_format_summary()

    def _apply_preferred_quality_to_all(self) -> None:
        if self.options_panel.advanced_formats():
            self.log(
                "Preferred quality applies to the simple resolution list - uncheck "
                "'Show advanced formats' to use it, or set each tab's format by hand."
            )
            return
        target = self.options_panel.preferred_quality()
        applied = sum(
            1 for tab in self.video_tabs.values()
            if tab.apply_preferred_quality(self.options_panel.media_type(), False, target)
        )
        if applied:
            self.log(f"Applied preferred quality ({target}) to {applied} checked video(s).")
            for url in self.video_tabs:
                self._refresh_card_for_url(url)
        else:
            self.log("No checked videos to apply preferred quality to yet.")

    def _apply_selected_format_to_all(self) -> None:
        """Phase 3: "Apply to all" button handler.

        Copies the selected card's format choices (quality, bitrate
        limit, fps, codecs) to every other card that has a valid check
        result. Source card comes from self._selected_tab() (a lookup
        by self._selected_url) instead of Phase 2's
        video_stack.currentWidget(), and each affected card is
        re-rendered at the end so its "1080p · H.264" summary chip
        reflects the newly-copied format."""
        source = self._selected_tab()
        if source is None or not source.check_result or not source.check_result.get("valid"):
            return

        media_type = self.options_panel.media_type()
        advanced = self.options_panel.advanced_formats()
        source_quality = source.quality_combo.currentText()
        selector = source.preset_format_selector
        applied = 0

        for target in self.video_tabs.values():
            if target is source or not target.check_result or not target.check_result.get("valid"):
                continue

            target.apply_preset_format_selector(selector)
            if media_type == "video":
                target.video_bitrate_limit = source.video_bitrate_limit
                if advanced:
                    source_info = source.video_format_map.get(source_quality) or {}
                    wanted_height = source_info.get("height")
                    choices = target.video_format_map
                    if source_quality in choices:
                        target.quality_combo.setCurrentText(source_quality)
                    elif choices and wanted_height:
                        nearest = min(
                            choices,
                            key=lambda label: abs((choices[label].get("height") or 0) - wanted_height),
                        )
                        target.quality_combo.setCurrentText(nearest)
                else:
                    target.apply_preferred_quality("video", False, source_quality)
                    if not advanced:
                        for source_combo, target_combo in (
                            (source.fps_combo, target.fps_combo),
                            (source.vcodec_combo, target.vcodec_combo),
                            (source.acodec_combo, target.acodec_combo),
                        ):
                            index = target_combo.findText(source_combo.currentText())
                            if index >= 0:
                                target_combo.setCurrentIndex(index)
            else:
                source_id = source.audio_format_map.get(source_quality)
                source_format = next(
                    (fmt for fmt in source.check_result.get("audio_formats", [])
                     if fmt.get("format_id") == source_id),
                    None,
                )
                if source_format and target.audio_format_map:
                    source_bitrate = source_format.get("abr") or 0
                    target_formats = target.check_result.get("audio_formats", [])
                    nearest_format = min(
                        target_formats,
                        key=lambda fmt: abs((fmt.get("abr") or 0) - source_bitrate),
                    ) if target_formats else None
                    if nearest_format:
                        label = next(
                            (name for name, format_id in target.audio_format_map.items()
                             if format_id == nearest_format.get("format_id")),
                            None,
                        )
                        if label:
                            target.quality_combo.setCurrentText(label)

            target.update_size_estimate(media_type, advanced)
            # Re-render every affected card so its format summary chip
            # reflects the newly-copied format.
            url_for_target = next(
                (u for u, t in self.video_tabs.items() if t is target), None,
            )
            if url_for_target:
                self._refresh_card_for_url(url_for_target)
            applied += 1

        self.log(tr("Applied the selected format to {count} other link(s).", "MainWindow").format(count=applied))
        self._refresh_format_summary()

    def _apply_quality_preset_to_all(self, selector: Optional[str]) -> None:
        preset_name = self.options_panel.quality_preset_combo.currentText()
        if selector is None:
            self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("audio"))
            self.log(f"Applied preset '{preset_name}': media type set to Audio.")
            return
        self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("video"))
        applied = sum(1 for tab in self.video_tabs.values() if tab.apply_preset_format_selector(selector))
        if applied:
            self.log(f"Applied preset '{preset_name}' to {applied} checked video(s).")
            for url in self.video_tabs:
                self._refresh_card_for_url(url)
        else:
            self.log(f"Preset '{preset_name}' will apply to videos as they finish checking.")
        self._pending_quality_preset = selector

    # ------------------------------------------------------------------
    # Building yt-dlp options for the queue
    # ------------------------------------------------------------------

    def _build_base_options(self, folder: Path, outtmpl: str) -> dict:
        from core.services import build_base_options
        retry_policy = self.options_panel.retry_policy()
        self.queue_manager.set_retry_policy(retry_policy)
        opts, aria2c_warning = build_base_options(
            self.options_panel, retry_policy, folder, outtmpl,
            aux_paths=self._aux_subfolder_paths(folder),
        )
        if aria2c_warning and not self._aria2c_missing_warned:
            self.log(aria2c_warning)
            self._aria2c_missing_warned = True
        return opts

    def _selection_needs_ffmpeg(self) -> bool:
        """Item 1: True when the current options will invoke an FFmpeg
        step (merge, remux, convert, embed, chapter-split, or
        SponsorBlock). Used by _add_all_to_queue's pre-download
        warning so an FFmpeg-less install warns before queueing
        rather than producing a Failed row per link.

        Deliberately permissive: returns True for any configuration
        where an FFmpeg subprocess is *likely*, because a false
        positive (warning when not strictly needed) is much cheaper
        than a false negative (silently queueing a batch that all
        fail). The user can always choose "Yes" to proceed."""
        op = self.options_panel
        if op.media_type() == "video":
            # Almost every video download from YouTube-style sites
            # merges separate video+audio streams; that's an FFmpeg
            # step. Only "Single format" (combined) downloads avoid
            # it, and we can't know the source layout before enqueue.
            return True
        if op.container() != "Auto":
            return True
        if op.audio_format() not in ("Auto",):
            return True
        if op.download_subs() or op.embed_subs():
            return True
        if op.download_thumb() and op.embed_thumb_in_file():
            return True
        if op.embed_metadata() or op.embed_chapters():
            return True
        if op.sponsorblock_enabled():
            return True
        if op.clip_enabled() or op.split_chapters():
            return True
        return False

    from contextlib import contextmanager as _cm  # noqa: E402 - local import for readability

    @_cm
    def _site_profile_applied(self, url: str, tab):
        """Item 50 / S4: temporarily apply the site profile for `url`'s host.
        ...
        """
        from core.base import site_profile_for_url
        profile = site_profile_for_url(url)
        if profile is None:
            yield
            return
        saved_panel = self.options_panel.current_settings_dict()
        saved_folder = self.folder_edit.text()
        saved_tab = None
        if tab is not None:
            saved_tab = {
                "selector": tab.preset_format_selector,
                "vbr": tab.video_bitrate_limit,
                "quality": tab.quality_combo.currentText(),
            }
        try:
            self.options_panel.apply_settings(profile.get("settings") or {})
            # Destination override: a profile that carries a
            # "destination" string overrides the session folder for
            # this one enqueue. The folder_edit is the source of
            # truth for _resolve_standalone_folder's base_folder
            # (see _add_all_to_queue, which now reads it inside the
            # with-block rather than using a pre-computed local).
            profile_destination = (profile.get("destination") or "").strip()
            if profile_destination:
                self.folder_edit.setText(profile_destination)
            if tab is not None:
                fmt = profile.get("format") or {}
                if fmt.get("selector"):
                    tab.apply_preset_format_selector(fmt["selector"])
                if fmt.get("vbr"):
                    try:
                        tab.video_bitrate_limit = int(fmt["vbr"])
                    except (TypeError, ValueError):
                        pass
                if fmt.get("quality") and tab.quality_combo.findText(fmt["quality"]) >= 0:
                    tab.quality_combo.setCurrentText(fmt["quality"])
            yield
        finally:
            self.options_panel.apply_settings(saved_panel)
            self.folder_edit.setText(saved_folder)
            if saved_tab is not None:
                tab.apply_preset_format_selector(saved_tab["selector"])
                tab.video_bitrate_limit = saved_tab["vbr"]
                if saved_tab["quality"] and tab.quality_combo.findText(saved_tab["quality"]) >= 0:
                    tab.quality_combo.setCurrentText(saved_tab["quality"])

    def _set_site_default_for_selected(self) -> None:
        """Item 50: save the current profile as the default for the
        selected link's host. Called from the "Set as site default"
        button shown when exactly one card is selected."""
        if self._selected_url is None:
            return
        from urllib.parse import urlparse
        try:
            host = (urlparse(self._selected_url).hostname or "").lower()
        except (ValueError, AttributeError):
            host = ""
        if host.startswith("www."):
            host = host[4:]
        if not host:
            return
        profile_data = self.download_preset_combo.currentData() or ""
        if not (profile_data.startswith("custom:") or profile_data.startswith("builtin:")):
            QMessageBox.information(
                self, tr("Set Site Default", "MainWindow"),
                tr(
                    "Select a saved or built-in profile in the Profile "
                    "dropdown first, then click again.",
                    "MainWindow",
                ),
            )
            return
        # S1: keep the "builtin:" prefix intact. site_profiles._resolve_profile
        # branches on profile_id.startswith("builtin:") to look up the
        # built-in profile - stripping the prefix turned "builtin:archive"
        # into "archive", which then fell through to the user-profile
        # lookup and matched nothing. Custom (user) profiles are stored
        # by bare id, so those still need the prefix stripped.
        if profile_data.startswith("builtin:"):
            profile_id = profile_data
        else:
            profile_id = profile_data.split(":", 1)[1]
        from core.base import set_site_profile
        if set_site_profile(host, profile_id):
            self._toast(
                tr("Profile saved as default for {host}.", "MainWindow").format(host=host),
                "success",
            )
        else:
            QMessageBox.warning(
                self, tr("Set Site Default", "MainWindow"),
                tr("Could not save the site profile.", "MainWindow"),
            )

    def _open_site_rules_dialog(self) -> None:
        from logins import SiteRulesDialog
        SiteRulesDialog(parent=self).exec()

    def _open_site_profiles_dialog(self) -> None:
        from dialogs import SiteProfilesDialog
        SiteProfilesDialog(parent=self).exec()

    def _aux_subfolder_paths(self, folder: Path) -> dict:
        """Item 52: build the yt-dlp `paths` dict for auxiliary files.

        Reads from the checkbox widgets for the same reason
        _category_folder_for does - a change in Settings → Downloads
        must affect downloads immediately, not just after a restart.
        """
        from core.services import aux_subfolder_paths
        checks = getattr(self, "_aux_subfolder_checks", {}) or {}
        enabled = {k: v.isChecked() for k, v in checks.items()}
        return aux_subfolder_paths(
            folder, enabled_checks=enabled, settings=self.settings,
        )

    def _history_video_ids(self) -> set:
        return {
            str(entry["video_id"]) for entry in self.history_widget.history
            if entry.get("status") == "Completed" and entry.get("video_id")
        }

    def _history_urls(self) -> set:
        return {
            normalize_url(entry["url"]) for entry in self.history_widget.history
            if entry.get("status") == "Completed" and entry.get("url")
        }

    def _history_duplicate(self, url: str, video_id: Optional[str]) -> Optional[dict]:
        normalized = normalize_url(url)
        return next((
            entry for entry in reversed(self.history_widget.history)
            if entry.get("status") == "Completed" and (
                (video_id and entry.get("video_id") == video_id)
                or (normalized and normalize_url(entry.get("url", "")) == normalized)
            )
        ), None)

    def _duplicate_action(self, url: str, video_id: Optional[str], title: str,
                          folder: Path, outtmpl: str, allow_overwrite: bool = True) -> str:
        # L22: if the user already chose "Skip all" or "Download all
        # anyway" earlier in this batch, honour it silently.
        if self._bulk_duplicate_choice is not None:
            return self._bulk_duplicate_choice
        files = self.queue_manager.existing_files_for_title(folder, outtmpl, title)
        queued = self.queue_manager.is_already_queued(url) or self.queue_manager.queued_item_for_video_id(video_id)
        history_entry = self._history_duplicate(url, video_id)
        reserved = self.queue_manager.title_is_reserved(folder, title)
        if not (files or queued or history_entry or reserved):
            return "download"

        reasons = []
        if history_entry:
            when = str(history_entry.get("date") or "")[:10]
            try:
                from datetime import datetime as _dt
                when = _dt.strptime(when, "%Y-%m-%d").strftime("%d %b %Y").lstrip("0")
            except ValueError:
                pass
            reasons.append(
                tr("You already downloaded this on {date}.", "MainWindow").format(date=when)
                if when else tr("This video appears in completed download history.", "MainWindow"))
            self._show_notification(tr("Already downloaded", "MainWindow"), title, False)
        if queued:
            reasons.append(tr("This video is already in the queue.", "MainWindow"))
        if files:
            reasons.append(tr("A file with this output name already exists:", "MainWindow") + "\n" + str(files[0]))
            self._show_notification(tr("File already exists", "MainWindow"), files[0].name, False)
        elif reserved:
            reasons.append(tr("Another queued download has reserved this filename.", "MainWindow"))

        box = QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(tr("Possible duplicate download", "MainWindow"))
        box.setText("\n\n".join(reasons))
        skip_btn = box.addButton(tr("Skip", "MainWindow"), QMessageBox.RejectRole)
        overwrite_btn = box.addButton(tr("Overwrite", "MainWindow"), QMessageBox.DestructiveRole)
        anyway_btn = box.addButton(tr("Download Anyway", "MainWindow"), QMessageBox.AcceptRole)
        # L22: batch-scoped choices. "Skip all" and "Download all
        # anyway" both stick for the rest of this Add-to-Queue call, so
        # a 100-item playlist that's already been downloaded doesn't
        # pop 100 identical dialogs.
        skip_all_btn = box.addButton(tr("Skip All", "MainWindow"), QMessageBox.RejectRole)
        anyway_all_btn = box.addButton(
            tr("Download All Anyway", "MainWindow"), QMessageBox.AcceptRole,
        )
        overwrite_btn.setEnabled(bool(
            allow_overwrite and (files or history_entry) and not queued and not reserved
        ))
        box.setDefaultButton(skip_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is overwrite_btn:
            return "overwrite"
        if clicked is anyway_btn:
            return "anyway"
        if clicked is skip_all_btn:
            self._bulk_duplicate_choice = "skip"
            return "skip"
        if clicked is anyway_all_btn:
            self._bulk_duplicate_choice = "anyway"
            return "anyway"
        return "skip"

    def _download_settings_snapshot(self, tab: VideoTabWidget, folder: Path) -> dict:
        """Snapshot of the options panel for this download. Persisted to
        the queue-state file and to every history entry, so the panel
        dict is scrubbed of credential-bearing fields before it leaves
        this method. See persistence._scrub_download_settings.

        Scrub here (at the source) rather than only at the persistence
        boundary, so the in-memory snapshot agrees with what ends up on
        disk: any future code that inspects item["download_settings"]
        sees the same scrubbed shape the file has, and there's exactly
        one place to reason about what's in it."""
        from core.services import download_settings_snapshot
        fps, vcodec, acodec = tab.friendly_filters()
        return download_settings_snapshot(
            panel=self.options_panel.current_settings_dict(),
            quick_preset=self.options_panel.quality_preset_combo.currentText(),
            folder=folder,
            quality=tab.quality_combo.currentText(),
            selector=tab.preset_format_selector,
            vbr=tab.video_bitrate_limit,
            fps=fps, vcodec=vcodec, acodec=acodec,
        )

    @staticmethod
    def _distinct_by_video_id(outtmpl: str, duplicate_action: str) -> str:
        """A video chosen with "Download Anyway" shares its title with a file already on disk. Numbering alone left
        the media file and its picture sharing names with the earlier download in some cases, and yt-dlp reuses a
        picture that is already there, so the new file got the old video's cover. The id makes every name unique."""
        if duplicate_action == "anyway" and "%(id)s" not in outtmpl and outtmpl.endswith(".%(ext)s"):
            return outtmpl[:-len(".%(ext)s")] + " [%(id)s].%(ext)s"
        return outtmpl

    def _build_download_options(self, tab: VideoTabWidget, folder: Path,
                                title_override: Optional[str] = None,
                                duplicate_action: str = "download",
                                outtmpl_override: Optional[str] = None):
        title = title_override or (tab.check_result["info"].get("title", "") if tab.check_result else "")
        base_outtmpl = outtmpl_override or self.options_panel.current_outtmpl()
        if duplicate_action == "overwrite":
            outtmpl = base_outtmpl
            reserved_title = self.queue_manager.reserve_exact_title(folder, title)
        elif duplicate_action == "anyway" and "%(title)s" not in base_outtmpl:
            outtmpl, reserved_title = self.queue_manager.reserve_unique_output_template(folder, base_outtmpl)
        else:
            outtmpl, reserved_title = self.queue_manager.reserve_unique_title(
                folder, base_outtmpl, title,
                self.options_panel.avoid_overwrite() or duplicate_action == "anyway",
            )
        outtmpl = self._distinct_by_video_id(outtmpl, duplicate_action)
        options = self._build_base_options(folder, outtmpl)
        if duplicate_action == "overwrite":
            options["overwrites"] = True
            options["continuedl"] = False
        result = tab.check_result
        media_type = self.options_panel.media_type()
        audio_formats = result["audio_formats"] if media_type == "audio" else None
        audio_format_id = tab.audio_format_map.get(tab.quality_combo.currentText()) if audio_formats else None
        video_format_info = None
        if media_type == "video" and self.options_panel.advanced_formats():
            video_format_info = tab.video_format_map.get(tab.quality_combo.currentText())
        fps, vcodec, acodec = tab.friendly_filters()
        options.update(self.options_panel.build_media_options(
            tab.quality_combo.currentText(), audio_formats, audio_format_id, video_format_info,
            format_selector_override=tab.preset_format_selector,
            fps=fps, vcodec=vcodec, acodec=acodec, max_vbr=tab.video_bitrate_limit,
        ))
        # If the user chose "skip embed, keep current format" from the
        # compatibility prompt, strip the EmbedThumbnail postprocessor
        # here. writethumbnail stays on so the thumbnail still lands as
        # a side file - only the attachment step is removed.
        if getattr(self, "_skip_embed_this_batch", False):
            pps = options.get("postprocessors")
            if isinstance(pps, list):
                options["postprocessors"] = [
                    pp for pp in pps if pp.get("key") != "EmbedThumbnail"
                ]
        return options, str(folder), reserved_title

    def _effective_base_folder(self, private: bool) -> Path:
        """The download folder as it is *now* (a site profile may have just
        changed the folder box), moved into the hidden subfolder when the
        download is private."""
        base = Path(self.folder_edit.text())
        if private:
            from core.utils import resolve_private_folder
            base = resolve_private_folder(base)
        return base

    def _resolve_standalone_folder(self, base_folder: Path, website: str,
                                    category_folder: str = "") -> Path:
        from core.services import resolve_standalone_folder
        return resolve_standalone_folder(
            base_folder, website,
            folder_structure=self.options_panel.folder_structure(),
            media_type=self.options_panel.media_type(),
            subdirectory_extractor=self.options_panel.subdirectory_extractor(),
            category_folder=category_folder,
            video_folder_name=self.settings.get("video_folder_name", "Videos"),
            audio_folder_name=self.settings.get("audio_folder_name", "Audio"),
        )

    def _category_folder_for(self, info: dict) -> str:
        """Item 51: resolve the category subfolder name for this info
        dict, or "" when auto-categorisation is disabled.

        Reads from the checkbox widgets, not self.settings: the
        settings dict is only harvested on close (`_current_settings_
        dict`), so a change made in Settings → Downloads would
        otherwise not affect downloads until the next app launch.
        Falls back to self.settings when the widgets don't exist yet
        (defensive - the only path that could run before _build_ui is
        a caller that enqueues programmatically, which doesn't exist).
        """
        from core.services import category_folder_for
        enabled = (
            self.categorize_enabled_check.isChecked()
            if hasattr(self, "categorize_enabled_check")
            else self.settings.get("categorize_enabled", False)
        )
        edits = (
            {k: v.text() for k, v in self._category_folder_edits.items()}
            if hasattr(self, "_category_folder_edits") else {}
        )
        return category_folder_for(
            info,
            enabled=enabled,
            category_folder_edits=edits,
            settings=self.settings,
        )

    def _open_save_folder(self, _unused: str = "") -> None:
        folder = Path(self.folder_edit.text())
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.critical(self, tr("Invalid folder", "MainWindow"), tr("Can't use that folder:\n{err}", "MainWindow").format(err=e))
            return
        from core.utils import open_folder
        open_folder(str(folder))

    # ------------------------------------------------------------------
    # Phase 5 items 1-2: speed-limit provider
    # ------------------------------------------------------------------

    def _current_per_site_request_delay(self, url: str):
        """#17: per-site request-delay provider.

        Returns (min_ms, max_ms) when a per-site delay is configured
        for this URL's host, or (None, None) when the per-site dict
        has no match (the global min/max_request_interval_ms already
        applied by _build_base_options is used in that case)."""
        from core.base import per_site_request_delay
        try:
            matched, delay_ms = per_site_request_delay(
                url, self.settings.get("per_site_request_delay_ms", {}),
            )
        except Exception:  # noqa: BLE001
            return None, None
        if matched:
            return delay_ms, delay_ms
        return None, None

    def _current_speed_limit(self, url: str = "") -> Optional[int]:
        """Composite speed-limit provider: per-site override first,
        then time-of-day schedule, then the manual limit."""
        # 1. Per-site override (Phase 5 item 2).
        from core.base import per_site_limit
        matched, limit = per_site_limit(
            url, self.settings.get("per_site_speed_limits", {}),
        )
        if matched:
            return limit
        # 2. Time-of-day schedule (Phase 5 item 1).
        from core.base import current_schedule
        matched, limit = current_schedule(
            self.settings.get("bandwidth_schedules", []),
        )
        if matched:
            return limit
        # 3. Manual limit from the queue widget's combo (fallback).
        return self.queue_widget.speed_limit_bytes()

    def _open_bandwidth_schedule_dialog(self) -> None:
        dlg = BandwidthScheduleDialog(
            self.settings.get("bandwidth_schedules", []),
            self.settings.get("per_site_speed_limits", {}),
            parent=self,
            per_site_request_delays=self.settings.get(
                "per_site_request_delay_ms", {}
            ),
        )
        if dlg.exec() == QDialog.Accepted:
            self.settings["bandwidth_schedules"] = dlg.result_schedules()
            self.settings["per_site_speed_limits"] = dlg.result_per_site_limits()
            self.settings["per_site_request_delay_ms"] = (
                dlg.result_per_site_request_delay()
            )
            self._toast(
                tr("Bandwidth settings updated.", "MainWindow"),
                "success",
            )
    # ------------------------------------------------------------------
    # Phase 5 item 8: queue completion action
    # ------------------------------------------------------------------

    def _on_queue_complete(self) -> None:
        action = str(self.settings.get("completion_action", "none") or "none").lower()
        if action not in ("sleep", "shutdown"):
            return
        try:
            delay = int(self.settings.get("completion_action_delay_seconds", 60) or 60)
        except (TypeError, ValueError):
            delay = 60
        self._completion_action_kind = action
        self._completion_action_remaining = max(10, delay)
        self._completion_action_timer.start()
        self._refresh_completion_banner()

    def _refresh_completion_banner(self) -> None:
        """Update (or create) the countdown banner."""
        if self._completion_action_kind == "sleep":
            title = tr("Queue complete - sleeping in {s}s", "MainWindow")
        else:
            title = tr("Queue complete - shutting down in {s}s", "MainWindow")
        message = title.format(s=self._completion_action_remaining)
        self._show_banner(
            "completion_action", "info", message,
            tr("Cancel", "MainWindow"),
            self._cancel_completion_action,
        )

    def _completion_still_valid(self, action: str) -> bool:
        """False when the countdown should be dropped: the user changed the
        completion action, or new work arrived since the queue finished."""
        current = str(self.settings.get("completion_action", "none") or "none").lower()
        if current != action:
            return False
        return not any(
            item.get("status") in ("Queued", "Downloading", "Verifying")
            for item in self.queue_manager.queue_items.values()
        )

    def _tick_completion_action(self) -> None:
        if not self._completion_still_valid(self._completion_action_kind):
            self._cancel_completion_action()
            return
        self._completion_action_remaining -= 1
        if self._completion_action_remaining <= 0:
            self._completion_action_timer.stop()
            self._dismiss_banner("completion_action")
            self._execute_completion_action()
            return
        self._refresh_completion_banner()

    def _cancel_completion_action(self) -> None:
        self._completion_action_timer.stop()
        self._completion_action_kind = ""
        self._completion_action_remaining = 0
        self._dismiss_banner("completion_action")
        self._toast(
            tr("Automatic action cancelled.", "MainWindow"),
            "info",
        )

    def _execute_completion_action(self) -> None:
        import platform
        import subprocess as _sp
        action = self._completion_action_kind
        self._completion_action_kind = ""
        if action not in ("sleep", "shutdown"):
            return
        if not self._completion_still_valid(action):
            return
        system = platform.system()
        try:
            if action == "sleep":
                if system == "Windows":
                    _sp.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
                elif system == "Darwin":
                    _sp.Popen(["pmset", "sleepnow"])
                else:
                    # Linux: loginctl first (no root needed for the
                    # logged-in user), systemctl as fallback.
                    try:
                        _sp.Popen(["loginctl", "suspend"])
                    except FileNotFoundError:
                        _sp.Popen(["systemctl", "suspend"])
                self.log(f"Completion action: sleep ({system})")
            else:  # shutdown
                if system == "Windows":
                    _sp.Popen(["shutdown", "/s", "/t", "0"])
                elif system == "Darwin":
                    _sp.Popen([
                        "osascript", "-e",
                        'tell app "System Events" to shut down',
                    ])
                else:
                    try:
                        _sp.Popen(["loginctl", "poweroff"])
                    except FileNotFoundError:
                        _sp.Popen(["systemctl", "poweroff"])
                self.log(f"Completion action: shutdown ({system})")
        except (OSError, FileNotFoundError) as exc:
            self.log(f"Completion action failed: {exc}")
            QMessageBox.warning(
                self, tr("Automatic action failed", "MainWindow"),
                tr(
                    "The queue completed successfully, but the automatic "
                    "{action} action could not be started:\n\n{error}\n\n"
                    "On Linux and macOS this can happen when the desktop "
                    "requires authentication for sleep/power-off. You may "
                    "need to run {action} manually.",
                    "MainWindow",
                ).format(action=action, error=exc),
            )

    # ------------------------------------------------------------------
    # Add to Queue
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Thumbnail-embed compatibility (WebM output can't hold a cover)
    # ------------------------------------------------------------------

    def _check_thumbnail_embed_compatibility(self) -> bool:
        """Return False if the user cancels the enqueue.

        Runs before any download is queued. Detects the case where the
        user has embed-thumbnail on but the output container can't hold
        an attached picture (WebM), and either recalls a saved
        preference or shows a dialog asking what to do.

        Also handles the audio side: with "Save as: Auto (keep
        original)" on a source whose audio lives in a .webm container,
        the output is likewise .webm and the embed fails. That case is
        flagged as "audio_auto" and worded slightly differently in the
        dialog, but the choices are the same."""
        from core.services import check_thumbnail_embed_compatibility
        action, reason = check_thumbnail_embed_compatibility(
            embed_thumb=self.options_panel.embed_thumb_in_file(),
            media_type=self.options_panel.media_type(),
            container=self.options_panel.container(),
            audio_format=self.options_panel.audio_format(),
            saved_choice=self.settings.get("thumbnail_webm_choice", ""),
        )
        if action == "ok":
            return True
        if action == "use_mkv":
            self._apply_thumbnail_embed_container_choice()
            return True
        if action == "skip_embed":
            self._skip_embed_this_batch = True
            return True
        # action == "ask"
        choice, remember = _ThumbnailEmbedChoiceDialog.ask(self, reason)
        if choice == "cancel":
            return False
        if remember:
            self.settings["thumbnail_webm_choice"] = choice
        if choice == "mkv":
            self._apply_thumbnail_embed_container_choice()
        elif choice == "skip":
            self._skip_embed_this_batch = True
        return True

    def _detect_thumbnail_incompatibility(self) -> str:
        """Returns "" if the current settings will produce a
        compatible container, or a short reason code:
        "video_webm", "video_auto_maybe_webm", "audio_auto_maybe_webm",
        "audio_wav". The reason code selects the wording in the dialog.

        Uses the container / audio-format settings rather than
        inspecting individual sources, because those are the only
        things that reliably determine the output container
        independent of which site the user pasted. A per-source check
        would be more precise but would also mean a different dialog
        per URL in a mixed batch - too much friction for too little
        gain."""
        from core.services import detect_thumbnail_incompatibility
        return detect_thumbnail_incompatibility(
            media_type=self.options_panel.media_type(),
            container=self.options_panel.container(),
            audio_format=self.options_panel.audio_format(),
        )

    def _apply_thumbnail_embed_container_choice(self) -> None:
        """Switch the container combo to MKV (video) or Opus (audio)
        so the embed works. Called when the user picks "switch format"
        from the compatibility dialog, or when a saved "mkv" preference
        exists."""
        if self.options_panel.media_type() == "video":
            if self.options_panel.container_combo.currentText() in ("Auto", "WebM"):
                self.options_panel.container_combo.setCurrentText("MKV")
        else:
            if self.options_panel.audio_format_combo.currentData() in ("Auto", "WAV"):
                # Switch to a compatible lossy container. Opus preserves
                # the source quality 1:1 (the file is re-containerized,
                # not re-encoded) and needs mutagen, which is now a
                # declared dependency.
                idx = self.options_panel.audio_format_combo.findData("Opus")
                if idx >= 0:
                    self.options_panel.audio_format_combo.setCurrentIndex(idx)

    def _check_format_fallbacks(self) -> bool:
        """Item 2: before enqueue, verify each tab's *exact* format
        request is still present in its check_result. Show a dialog
        offering the closest available format when it isn't, and let
        the user pick "use closest", "skip this link", or "cancel
        the whole batch". Returns False only when the user cancels
        the batch entirely.

        Silently changing a requested format is what this is
        avoiding: the current post-download ``format_warning`` in
        ``_complete_download`` detects the mismatch *after* the file
        lands, which means the user waited for a download at the
        wrong quality and only learned about it afterwards. Detecting
        it here — while the check_result is still fresh and the user
        can act on it — is strictly better.

        Only exact-format requests are checked (``format_id`` or a
        selector whose video side is a specific ``format_id``). Simple
        mode's filter-based selectors fall back by design and are
        excluded: their "best matching" is the whole point."""
        from core.queue_manager import _requested_video_format_id

        to_skip: set = set()
        for url, tab in list(self.video_tabs.items()):
            result = tab.check_result
            if not result or not result.get("valid"):
                continue
            selector = tab.preset_format_selector or ""
            wanted_id = _requested_video_format_id(selector)
            if not wanted_id:
                continue
            formats = result.get("formats") or []
            if not formats:
                continue
            if any(str(f.get("format_id")) == wanted_id for f in formats):
                continue  # exact match present - nothing to do

            # The exact format is gone. Find the closest substitute:
            # prefer same-codec same-height, then same-height any-codec,
            # then nearest height.
            def height_of(fmt):
                try:
                    return int(fmt.get("height") or 0)
                except (TypeError, ValueError):
                    return 0

            wanted_height = None
            wanted_codec_prefix = None
            # The wanted format_id isn't in formats anymore, so we
            # can't read its height from the result - it was removed
            # upstream. Best we can do is read it from the tab's
            # last-remembered video_format_map key (if the user
            # picked via Advanced mode) or fall back to nothing.
            vfm = tab.video_format_map or {}
            for label, info in vfm.items():
                if str(info.get("format_id")) == wanted_id:
                    wanted_height = info.get("height")
                    vcodec_raw = str(info.get("vcodec") or "").lower()
                    for prefix in ("avc1", "hvc1", "hev1", "vp9", "av01"):
                        if vcodec_raw.startswith(prefix):
                            wanted_codec_prefix = prefix
                            break
                    break

            candidates = [f for f in formats if height_of(f) > 0]
            if not candidates:
                # No usable substitute at all - skip this link.
                to_skip.add(url)
                continue

            def sort_key(f):
                h = height_of(f)
                same_h = 0 if (wanted_height and h == wanted_height) else 1
                if wanted_height:
                    h_dist = abs(h - int(wanted_height))
                else:
                    h_dist = -h  # prefer highest if wanted_height unknown
                same_codec = 0
                if wanted_codec_prefix:
                    vc = str(f.get("vcodec") or "").lower()
                    same_codec = 0 if vc.startswith(wanted_codec_prefix) else 1
                return (same_h, h_dist, same_codec)

            best = min(candidates, key=sort_key)
            best_id = str(best.get("format_id") or "")
            best_label = ""
            for name, info in vfm.items():
                if str(info.get("format_id")) == best_id:
                    best_label = name
                    break
            if not best_label:
                h = height_of(best)
                best_label = f"{h}p" if h else best_id

            box = QMessageBox(self)
            box.setTextFormat(Qt.PlainText)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(tr("Requested format unavailable", "MainWindow"))
            box.setText(tr(
                "This link's format {wanted} is no longer offered by "
                "the source. The closest available format is {label}.",
                "MainWindow",
            ).format(wanted=wanted_id, label=best_label))
            use_btn = box.addButton(
                tr("Use closest format", "MainWindow"),
                QMessageBox.AcceptRole,
            )
            box.addButton(
                tr("Skip this link", "MainWindow"),
                QMessageBox.RejectRole,
            )
            cancel_btn = box.addButton(
                tr("Cancel batch", "MainWindow"),
                QMessageBox.DestructiveRole,
            )
            box.setDefaultButton(use_btn)
            box.exec()
            clicked = box.clickedButton()
            # L1: same Esc-handling fix as _check_filter_fallbacks.
            if clicked is None or clicked is cancel_btn:
                return False
            if clicked is use_btn:
                tab.apply_preset_format_selector(best_id)
                self.log(
                    f"Format fallback: {url} - substituted {best_id} "
                    f"for missing {wanted_id}."
                )
                self._refresh_card_for_url(url)
            else:
                to_skip.add(url)

        for url in to_skip:
            self.log(f"Skipped {url}: requested format unavailable.")
            self._remove_video_tab(url)
        if to_skip:
            # N6: also take the link out of the URL box, or the next scan
            # adds it straight back.
            kept = [line for line in self.url_text.toPlainText().splitlines()
                    if line.strip() not in to_skip
                    and not (set(self._extract_url_candidates(line)) & to_skip)]
            self.url_text.setPlainText("\n".join(kept))
        return True

    def _check_filter_fallbacks(self) -> bool:
        """Return False if the user cancels the batch.

        The exact-format prompt in `_check_format_fallbacks` fires only
        when a concrete `format_id` is missing. Simple-mode filters
        (fps / vcodec / acodec) use yt-dlp's `<=?` and `^=` clauses,
        which *fall back silently* when nothing matches. This prompts
        before enqueue so the user sees the mismatch while still able
        to change it - not after a file lands at a different quality.

        Skips:
          * non-video tabs,
          * tabs whose `_filters_active` is False (Advanced mode or
            audio - the friendly combos aren't consulted),
          * tabs with a `preset_format_selector` set - the override
            wins over filters, so a filter mismatch has no effect.
        """
        from core.utils import (
            available_fps_values, available_vcodec_labels,
            available_acodec_labels,
        )

        to_skip: set = set()
        for url, tab in list(self.video_tabs.items()):
            result = tab.check_result
            if not result or not result.get("valid"):
                continue
            if not tab.has_friendly_filters():
                continue
            if tab.preset_format_selector:
                continue
            fps, vcodec, acodec = tab.friendly_filters()
            if not any((fps, vcodec, acodec)):
                continue
            formats = result.get("formats") or []
            if not formats:
                continue

            mismatches = []
            if fps and fps not in available_fps_values(formats):
                mismatches.append((tr("FPS", "MainWindow"), str(fps)))
            if vcodec and vcodec not in available_vcodec_labels(formats):
                mismatches.append((tr("Video codec", "MainWindow"), vcodec))
            if acodec and acodec not in available_acodec_labels(formats):
                mismatches.append((tr("Audio codec", "MainWindow"), acodec))
            if not mismatches:
                continue

            labels = ", ".join(f"{label}={value}" for label, value in mismatches)
            box = QMessageBox(self)
            box.setTextFormat(Qt.PlainText)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(
                tr("Requested filter not available", "MainWindow"))
            box.setText(
                tr(
                    "This link doesn't offer any format matching the "
                    "selected filter(s): {filters}.\n\n"
                    "yt-dlp would fall back to the best available format, "
                    "which may not be what you picked.",
                    "MainWindow",
                ).format(filters=labels))
            relax_btn = box.addButton(
                tr("Relax filters for this link", "MainWindow"),
                QMessageBox.AcceptRole,
            )
            box.addButton(
                tr("Skip this link", "MainWindow"),
                QMessageBox.RejectRole,
            )
            cancel_btn = box.addButton(
                tr("Cancel batch", "MainWindow"),
                QMessageBox.DestructiveRole,
            )
            box.setDefaultButton(relax_btn)
            box.exec()
            clicked = box.clickedButton()
            # L1: pressing Esc or closing the dialog returns None from
            # clickedButton(). Without the None check that fell into the
            # "Skip this link" branch below, silently dropping the user's
            # link on what they might have intended as "get me out of
            # here". Treat any non-explicit click as Cancel batch - the
            # user gets another chance to fix the filters.
            if clicked is None or clicked is cancel_btn:
                return False
            if clicked is relax_btn:
                any_label = tr("Any", "VideoTab")
                for label, _value in mismatches:
                    combo = {
                        tr("FPS", "MainWindow"): tab.fps_combo,
                        tr("Video codec", "MainWindow"): tab.vcodec_combo,
                        tr("Audio codec", "MainWindow"): tab.acodec_combo,
                    }[label]
                    combo.blockSignals(True)
                    combo.setCurrentText(any_label)
                    combo.blockSignals(False)
                tab.update_size_estimate(
                    self.options_panel.media_type(),
                    self.options_panel.advanced_formats(),
                )
                self._refresh_card_for_url(url)
                self._check_user_constraints_after_check(url, result)
                self.log(f"Filter fallback: {url} - relaxed {labels}")
            else:
                to_skip.add(url)

        for url in to_skip:
            self.log(f"Skipped {url}: requested filters unavailable.")
            self._remove_video_tab(url)
        if to_skip:
            # Same as the format-fallback skip: drop the line too, or the
            # next scan adds the link straight back.
            kept = [line for line in self.url_text.toPlainText().splitlines()
                    if line.strip() not in to_skip
                    and not (set(self._extract_url_candidates(line)) & to_skip)]
            self.url_text.setPlainText("\n".join(kept))
        return True

    def _open_site_grabber(self, start_url: str = "") -> None:
        """List the files a web page links to; the ticked ones go into the link box like pasted links."""
        from grabber import SiteGrabberDialog
        from core.utils import parse_custom_headers
        panel = self.options_panel
        headers = {}
        if panel.user_agent():
            headers["User-Agent"] = panel.user_agent()
        if panel.referer():
            headers["Referer"] = panel.referer()
        headers.update({k: v for k, v in parse_custom_headers(panel.custom_headers()).items()
                        if k.lower() not in ("cookie", "authorization")})
        if not start_url:
            existing = self._extract_url_candidates(self.url_text.toPlainText())
            start_url = existing[0] if len(existing) == 1 else ""
        dialog = SiteGrabberDialog(start_url, {"proxy": panel.proxy(), "http_headers": headers}, self)
        try:
            if dialog.exec() and dialog.selected_urls():
                current = self.url_text.toPlainText().rstrip()
                added = "\n".join(dialog.selected_urls())
                self.url_text.setPlainText((current + "\n" if current else "") + added)
                self.log(f"Site grabber: added {len(dialog.selected_urls())} link(s) from {dialog.url_edit.text()}")
        finally:
            dialog.deleteLater()

    def _send_torrent_links(self) -> None:
        """Open the Add torrents dialog with the pasted magnet / .torrent links; remove them from the box once added."""
        from core import torrent as torrent_core
        text = self.url_text.toPlainText()
        links = torrent_core.torrent_links_from_text(text)
        if not links:
            return
        dialog_accepted = self.torrents_page.add_dialog(links)
        if dialog_accepted:
            kept = [line for line in text.splitlines() if not any(link in line for link in links)]
            self.url_text.setPlainText("\n".join(kept))
            self._show_page("torrents")

    def _add_all_to_queue(self) -> None:
        # Reset the per-batch "skip embed" flag BEFORE anything can
        # early-return. _check_thumbnail_embed_compatibility (called a
        # few lines below) sets this flag again when the user - or a
        # saved preference - asks for the embed to be skipped. Doing
        # the reset here, rather than at the end of the method,
        # guarantees that a cancelled or failed previous run can't leak
        # the flag into this one. The early returns below are: no
        # links, still checking, cancelled compatibility prompt,
        # unwritable folder, cancelled playlist dialog, declined large-
        # playlist confirmation - every one of them used to skip the
        # trailing reset and leave the flag True, which silently
        # stripped EmbedThumbnail from the *next* batch's options even
        # when the user had picked "switch to MKV".
        self._skip_embed_this_batch = False
        # L22: reset the sticky duplicate choice at the start of each
        # bulk operation. A "Skip all" from a previous playlist must not
        # silently suppress every duplicate in this new one.
        self._bulk_duplicate_choice = None

        if not self.video_tabs and self._torrent_links_btn.isVisible():
            self._send_torrent_links()               # the box holds only torrent links: send them where they belong
            return
        if not self.video_tabs:
            QMessageBox.warning(self, tr("No links", "MainWindow"), tr("Paste at least one video URL first.", "MainWindow"))
            return
        if self._checking_count > 0:
            QMessageBox.information(self, tr("Still checking", "MainWindow"), tr("Some links are still being checked - please wait a moment.", "MainWindow"))
            return
        # NEW: ask about the WebM-thumbnail conflict before doing any
        # of the enqueue work. Returns False if the user cancels; may
        # set self._skip_embed_this_batch if they choose "skip embed";
        # may change the container choice if they choose "switch to
        # MKV"; may save a persistent preference if they tick
        # "remember my choice".
        if not self._check_thumbnail_embed_compatibility():
            return

        # Item 2: catch silent format substitutions *before* the
        # download runs. If a link's exact requested format is no
        # longer offered by the source, offer the closest available
        # format here rather than silently downloading something
        # different (or, worse, letting yt-dlp fall back to "best").
        if not self._check_format_fallbacks():
            return

        # B1: same pre-enqueue prompt, but for the Simple-mode filters.
        # Exact-format-id and filter-based selectors are orthogonal
        # (the id lives in `preset_format_selector`, the filters live
        # in the friendly combos), but running them back to back in
        # one pass keeps the "pause and ask" UX consistent - the user
        # fixes one thing, then the next, without ever reaching the
        # queue in an untested-options state.
        if not self._check_filter_fallbacks():
            return

        # Item 1: pre-download FFmpeg check. Merging, remuxing, audio
        # conversion, subtitle embedding, chapter splitting and
        # SponsorBlock all require FFmpeg. If the current selection
        # needs it and the binary isn't available, warn once before
        # any item is queued so the user doesn't discover the problem
        # from a Failed row after a full round-trip to the extractor.
        # Cheap check - the search is memoised in utils._find_binary.
        from core.utils import find_ffmpeg
        if find_ffmpeg() is None and self._selection_needs_ffmpeg():
            reply = QMessageBox.warning(
                self,
                tr("FFmpeg is required", "MainWindow"),
                tr(
                    "The current download options need FFmpeg "
                    "(merging audio+video, remuxing, converting, or "
                    "embedding), but no FFmpeg binary was found.\n\n"
                    "The download will likely fail. Install FFmpeg "
                    "(see the Diagnostics Center) or change the "
                    "options to avoid the FFmpeg-requiring step.\n\n"
                    "Continue anyway?", "MainWindow",
                ),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        # Item 20: burn-in falls back to embed when it can't be done
        # cleanly. build_media_options has already decided the actual
        # PP, but there's no log handle there - announce the fallback
        # here where the user will see it.
        if (
            self.options_panel.download_subs()
            and self.options_panel.subtitle_delivery_mode() == "burn_in"
            and self.options_panel.media_type() == "video"
        ):
            _langs = self.options_panel.sub_langs()
            if len(_langs) != 1:
                self.log(
                    f"Burn-in requires exactly one subtitle language; "
                    f"{len(_langs)} selected. Falling back to embed for "
                    "this batch."
                )
        
        # M14: validate the clip range before doing any enqueue work.
        # An invalid clip time used to be silently coerced to 0.0 (or
        # to "no clip at all"), which meant a typo downloaded the
        # whole video. Fail loud instead, and point at the field
        # that needs fixing.
        if self.options_panel.clip_enabled():
            from core.utils import validate_clip
            ok, error = validate_clip(
                self.options_panel.clip_start(), self.options_panel.clip_end(),
            )
            if not ok:
                QMessageBox.warning(
                    self, tr("Invalid clip range", "MainWindow"),
                    tr(
                        "The clip time range is invalid: {error}\n\n"
                        "Fix the clip fields in Advanced options, or uncheck "
                        "\"Clip a time range only\".", "MainWindow",
                    ).format(error=error),
                )
                return

        base_folder = Path(self.folder_edit.text())

        try:
            base_folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.critical(self, tr("Invalid folder", "MainWindow"), tr("Can't use that folder:\n{err}", "MainWindow").format(err=e))
            return

        is_private = self.private_mode_check.isChecked()
        if is_private:
            from core.utils import resolve_private_folder
            base_folder = resolve_private_folder(base_folder)

        writable_ok, writable_detail = check_folder_writable(str(base_folder))
        if not writable_ok:
            QMessageBox.critical(self, tr("Invalid folder", "MainWindow"), writable_detail)
            return

        self._pending_playlist_choices = {}
        if not self._choose_playlist_downloads():
            return
        if not self._confirm_playlist_dry_run(base_folder):
            return
        if not self._confirm_enough_space(base_folder):
            return

        added = 0
        skipped_invalid = 0
        skipped_duplicate = 0
        skipped_by_rules = 0

        for url, tab in list(self.video_tabs.items()):
            if not self._url_allowed(url):
                skipped_by_rules += 1
                continue
            result = tab.check_result
            if not result or not result.get("valid"):
                skipped_invalid += 1
                continue

            if result.get("direct") and is_metalink_url(url):
                # A Metalink expands into one download per file it lists, each with its mirrors and checksum.
                try:
                    with self._site_profile_applied(url, tab):
                        file_folder = self._effective_base_folder(is_private)
                        jobs = build_metalink_jobs(self.options_panel, file_folder,
                                                   self.options_panel.retry_policy(), url,
                                                   result.get("website", "Direct"))
                except MetalinkError:
                    skipped_invalid += 1
                    continue
                for job in jobs:
                    job.enqueue_with(self.queue_manager)
                    added += 1
                continue

            if result.get("direct"):
                # A plain file: no format, subtitle or playlist choices, so it goes straight to the direct engine.
                with self._site_profile_applied(url, tab):
                    file_folder = self._effective_base_folder(is_private)
                    job = build_direct_job(self.options_panel, file_folder, self.options_panel.retry_policy(),
                                           url, result.get("website", "Direct"))
                expected = getattr(self, "_expected_sha256", {}).get(url, "")
                if expected:
                    job.options["direct_sha256"] = expected
                job.enqueue_with(self.queue_manager)
                added += 1
                continue

            is_playlist = result["is_playlist"]
            playlist_choice = self._pending_playlist_choices.get(url)
            if is_playlist and playlist_choice:
                # S4: site profiles wrap playlist enqueues too. Without
                # this, a user who set "archive MKV" as the youtube.com
                # default got archive MKV for single videos but the
                # panel's *current* format for every entry in a
                # playlist.
                with self._site_profile_applied(url, tab):
                    playlist_base = self._effective_base_folder(is_private)
                    if playlist_choice["mode"] == "video":
                        added += self._enqueue_selected_playlist_video(
                            tab, result, playlist_base, private=is_private,
                            naming_template=playlist_choice.get("naming_template"),
                        )
                    elif playlist_choice["mode"] == "selected":
                        added += self._enqueue_selected_playlist_entries(
                            tab, result, playlist_base, private=is_private,
                            selected_entries=playlist_choice.get("entries", []),
                            naming_template=playlist_choice.get("naming_template"),
                        )
                    else:
                        added += self._enqueue_playlist_group(
                            tab, result, playlist_base, private=is_private,
                            selected_range=(playlist_choice["start"], playlist_choice["end"]),
                            naming_template=playlist_choice.get("naming_template"),
                        )
                continue
            # Item 50 / S4: apply the site default profile (if one exists
            # for this URL's host) BEFORE folder resolution, duplicate
            # checking, and option building. The profile's destination
            # ("destination" field in the profile dict, loaded into the
            # panel via apply_settings) and its duplicate-avoid setting
            # both need to be in force by the time _resolve_standalone_folder
            # and _duplicate_action run.
            #
            # The context manager restores the panel afterwards, so a
            # mixed-site batch queues each URL with its own site profile
            # without disturbing the session panel.
            with self._site_profile_applied(url, tab):
                category_folder = self._category_folder_for(result["info"])
                # Read folder_edit inside the with-block: the site
                # profile may have overridden the destination, and
                # base_folder (the pre-loop snapshot) is stale.
                effective_base = site_folder(url, self._effective_base_folder(is_private))
                folder = self._resolve_standalone_folder(
                    effective_base, result.get("website", ""),
                    category_folder=category_folder,
                )
                title = result["info"].get("title", url)
                website = result.get("website", "Unknown")
                duplicate_action = self._duplicate_action(
                    url, result.get("video_id"), title, folder,
                    self.options_panel.current_outtmpl(),
                )
                if duplicate_action == "skip":
                    skipped_duplicate += 1
                    continue
                options, reserved_folder, reserved_title = self._build_download_options(
                    tab, folder, duplicate_action=duplicate_action,
                )
                job = DownloadJob(
                    url=url, options=options, title=title, folder=str(folder), website=website,
                    reserved_folder=reserved_folder, reserved_title=reserved_title,
                    private=is_private, video_id=result.get("video_id"),
                    download_settings=self._download_settings_snapshot(tab, folder),
                    retry_policy=self.options_panel.retry_policy(),
                    estimated_size_bytes=tab.estimate_size_bytes(
                        self.options_panel.media_type(),
                        self.options_panel.advanced_formats(),
                    ),
                )
            job.enqueue_with(self.queue_manager)
            added += 1

        notes = []
        if skipped_invalid:
            notes.append(f"skipped {skipped_invalid} link(s) still checking or invalid")
        if skipped_duplicate:
            notes.append(f"skipped {skipped_duplicate} already-queued video(s)")
        if skipped_by_rules:
            notes.append(f"skipped {skipped_by_rules} URL(s) blocked by host rules")
        if notes:
            self.log("Add to queue: " + ", ".join(notes) + ".")
        if added == 0 and not notes:
            QMessageBox.information(self, tr("Nothing to add", "MainWindow"), tr("None of the links have finished checking yet.", "MainWindow"))
        elif added:
            # If the queue is held, a plain "Added N" success toast is
            # actively misleading: the user has just been told their
            # download was accepted, and it's sitting Queued because
            # pause_all is still holding the queue. Say so explicitly,
            # and use the warning level so it doesn't get lost.
            if self.queue_manager.queue_paused:
                self._toast(
                    tr(
                        "Added {count} to the queue. The queue is paused, "
                        "so they will wait until you resume it.", "MainWindow",
                    ).format(count=added),
                    "warning",
                )
            else:
                self._toast(
                    tr("Added {count} to the queue.", "MainWindow").format(count=added),
                    "success",
                )

    def _choose_playlist_downloads(self) -> bool:
        self._pending_playlist_choices = {}
        for url, tab in self.video_tabs.items():
            result = tab.check_result
            if not (result and result.get("valid") and result.get("is_playlist") and result.get("entries")):
                continue
            entries = result["entries"]
            selected = result.get("selected_video_entry")
            if selected is None and result.get("selected_video_id"):
                selected = next(
                    (entry for entry in entries if str(entry.get("id")) == result["selected_video_id"]),
                    None,
                )
            selected_label = (
                selected.get("title") or selected.get("id") or resolve_entry_url(selected)
                if selected else ""
            )
            dialog = PlaylistPicker(
                result["info"].get("title", "Playlist"), len(entries),
                selected_label, entries, self,
                is_channel=result.get("url_type") == "channel",
                url=url,
                cookie_opts=self.options_panel.cookie_ydl_options(),
                proxy=self.options_panel.proxy(),
                known_ids=self._history_video_ids(),
                known_urls=self._history_urls(),
            )
            if not dialog.exec():
                self._pending_playlist_choices.clear()
                return False
            choice = dialog.choice()
            if choice["mode"] == "video":
                choice["entry"] = selected
            elif choice["mode"] == "selected":
                choice["entries"] = [entry for entry in choice.get("entries", []) if entry]
            self._pending_playlist_choices[url] = choice
        return True

    def _playlist_dry_run_specs(self) -> list:
        specs = []
        for tab in self.video_tabs.values():
            result = tab.check_result
            choice = self._pending_playlist_choices.get(tab.url)
            if not (
                result and result.get("valid") and result.get("is_playlist")
                and choice and choice["mode"] in ("all", "range", "selected")
            ):
                continue
            entries = result.get("entries") or []
            if choice["mode"] == "selected":
                selected_entries = list(choice.get("entries") or [])
                count = min(len(selected_entries), MAX_PLAYLIST_ENTRIES_TO_QUEUE)
                if count <= 0:
                    continue
                estimate = estimate_playlist_total_size(
                    result.get("formats") or [], tab.quality_combo.currentText(), count
                )
                specs.append({
                    "title": result["info"].get("title") or "Playlist",
                    "count": count,
                    "estimate": estimate,
                })
                continue
            start, end = choice["start"], choice["end"]
            if start > 1 or end < len(entries):
                entries = entries[start - 1:end]
            count = min(len(entries), MAX_PLAYLIST_ENTRIES_TO_QUEUE)
            if count <= 0:
                continue
            estimate = estimate_playlist_total_size(
                result.get("formats") or [], tab.quality_combo.currentText(), count
            )
            specs.append({
                "title": result["info"].get("title") or "Playlist",
                "count": count,
                "estimate": estimate,
            })
        return specs

    def _estimate_batch_bytes(self):
        """(total estimated bytes, complete?) for everything about to be
        queued: single videos from their chosen format, playlists from the
        sampled first video times the number of items."""
        total = 0
        complete = True
        for tab in self.video_tabs.values():
            result = tab.check_result
            if not (result and result.get("valid")) or result.get("is_playlist"):
                continue
            size = tab.estimate_size_bytes(
                self.options_panel.media_type(), self.options_panel.advanced_formats(),
            )
            if size:
                total += size
            else:
                complete = False
        for spec in self._playlist_dry_run_specs():
            if spec["estimate"]:
                total += spec["estimate"]
            else:
                complete = False
        return total, complete



    def _enqueue_playlist_group(self, tab: VideoTabWidget, result: dict, base_folder: Path,
                                 private: bool = False,
                                 selected_range: Optional[tuple] = None,
                                 naming_template: Optional[str] = None) -> int:
        entries = result.get("entries") or []
        start, end = selected_range or (1, len(entries))
        if start > 1 or end < len(entries):
            entries = entries[start - 1:end]
            self.log(f"Playlist range: queuing items {start}-{end} of the playlist.")

        total_found = len(entries)
        if total_found > MAX_PLAYLIST_ENTRIES_TO_QUEUE:
            self.log(
                f"Playlist has {total_found} videos - only queuing the first "
                f"{MAX_PLAYLIST_ENTRIES_TO_QUEUE} to keep the queue manageable. "
                "Run Add All to Queue again later to queue more (duplicates are skipped)."
            )
            entries = entries[:MAX_PLAYLIST_ENTRIES_TO_QUEUE]

        playlist_title = result["info"].get("title") or "Playlist"
        # Item 51: category folder goes between the extractor folder
        # (when on) and the playlist title (when on), so a music
        # playlist lands in .../Music/My Album/ not .../My Album/Music/.
        playlist_category = self._category_folder_for(result["info"])
        playlist_folder = resolve_playlist_folder(
            base_folder, playlist_title, result.get("website", ""),
            subdirectory_extractor=self.options_panel.subdirectory_extractor(),
            subdirectory_playlist_title=self.options_panel.subdirectory_playlist_title(),
            category_folder=playlist_category,
        )
        template = naming_template or self.options_panel.current_outtmpl()
        group_id = self.queue_manager.new_group_id()

        playlist_quality_value = tab.quality_combo.currentText()
        preset_override = tab.preset_format_selector
        if self.options_panel.media_type() == "video" and self.options_panel.advanced_formats():
            info = tab.video_format_map.get(tab.quality_combo.currentText())
            height = info.get("height") if info else None
            playlist_quality_value = f"{height}p" if height else "Best"
            self.log(
                f"'{playlist_title}': advanced format picks are only sampled from the first "
                f"video, so playlist entries will target {playlist_quality_value} instead."
            )

        playlist_fps, playlist_vcodec, playlist_acodec = tab.friendly_filters()

        added = 0
        skipped_duplicate = 0
        skipped_unresolved = 0
        skipped_by_rules = 0
        # Item 2: reverse_order reverses the *queue order* but preserves
        # each entry's original playlist index (so %(playlist_index)03d
        # filenames still match the source's order, not the reversed
        # one). Build the (index, entry) pairs first, then flip if
        # requested.
        reverse_order = bool(
            (self._pending_playlist_choices.get(tab.url) or {}).get("reverse_order")
        )
        indexed_entries = list(enumerate(entries, start=start))
        if reverse_order:
            indexed_entries.reverse()
        for index, entry in indexed_entries:
            video_url = resolve_entry_url(entry)
            if not video_url:
                skipped_unresolved += 1
                continue
            if not self._url_allowed(video_url):
                skipped_by_rules += 1
                continue
            title = entry.get("title") or "Untitled"
            entry_template = resolve_outtmpl_for_entry(template, index)
            duplicate_action = self._duplicate_action(
                video_url, str(entry.get("id") or "") or None, title,
                playlist_folder, entry_template,
            )
            if duplicate_action == "skip":
                skipped_duplicate += 1
                continue

            if duplicate_action == "overwrite":
                reserved_title = self.queue_manager.reserve_exact_title(playlist_folder, title)
            elif duplicate_action == "anyway" and "%(title)s" not in entry_template:
                entry_template, reserved_title = self.queue_manager.reserve_unique_output_template(
                    playlist_folder, entry_template,
                )
            else:
                entry_template, reserved_title = self.queue_manager.reserve_unique_title(
                    playlist_folder, entry_template, title,
                    self.options_panel.avoid_overwrite() or duplicate_action == "anyway",
                )
            entry_template = self._distinct_by_video_id(entry_template, duplicate_action)
            options = self._build_base_options(playlist_folder, entry_template)
            if duplicate_action == "overwrite":
                options["overwrites"] = True
                options["continuedl"] = False
            options.update(self.options_panel.build_media_options(
                playlist_quality_value, audio_formats=None, format_selector_override=preset_override,
                fps=playlist_fps, vcodec=playlist_vcodec, acodec=playlist_acodec,
                max_vbr=tab.video_bitrate_limit,
            ))
            # Match _build_download_options: a "skip embed" choice made
            # for this batch is honored on every item, playlist entries
            # included. Without this, a batch containing a playlist
            # got EmbedThumbnail on every playlist entry even though
            # the user had picked "skip embed" — which then silently
            # no-ops on the WebM sources that triggered the prompt, and
            # orphans the .webp side file next to the download.
            if getattr(self, "_skip_embed_this_batch", False):
                pps = options.get("postprocessors")
                if isinstance(pps, list):
                    options["postprocessors"] = [
                        pp for pp in pps if pp.get("key") != "EmbedThumbnail"
                    ]

            job = DownloadJob(
                url=video_url, options=options, title=title, folder=str(playlist_folder),
                group_id=group_id, website=result.get("website", "Unknown"),
                reserved_folder=str(playlist_folder), reserved_title=reserved_title,
                group_title=playlist_title, private=private,
                video_id=str(entry.get("id") or "") or None,
                download_settings=self._download_settings_snapshot(tab, playlist_folder),
                retry_policy=self.options_panel.retry_policy(),
                # Same estimate for every entry: only the sample
                # video's formats are known at enqueue time. Rough,
                # but better than 0 for the queue-wide remaining
                # figure, which otherwise can't see queued items.
                estimated_size_bytes=tab.estimate_size_bytes(
                    self.options_panel.media_type(),
                    self.options_panel.advanced_formats(),
                ),
            )
            # L21: enqueue without auto-start so a batch of N items
            # doesn't call _try_start_next (O(n)) N times.
            job.enqueue_with(self.queue_manager, auto_start=False)
            self._request_entry_thumbnail(video_url, entry)
            added += 1

        # L21: single scheduler kick after the whole batch is queued.
        if added:
            self.queue_manager._try_start_next()

        if skipped_duplicate or skipped_unresolved or skipped_by_rules:
            self.log(
                f"'{playlist_title}': skipped {skipped_duplicate} already-queued and "
                f"{skipped_unresolved} unresolvable and {skipped_by_rules} blocked video(s)."
            )
        if added == 0:
            self.log(f"'{playlist_title}': nothing new to queue.")

        return added

    def _enqueue_selected_playlist_entries(self, tab: VideoTabWidget, result: dict, base_folder: Path,
                                           private: bool = False,
                                           selected_entries: Optional[list] = None,
                                           naming_template: Optional[str] = None) -> int:
        entries = list(selected_entries or [])
        if not entries:
            return 0
        playlist_title = result["info"].get("title") or "Playlist"
        playlist_category = self._category_folder_for(result["info"])
        playlist_folder = resolve_playlist_folder(
            base_folder, playlist_title, result.get("website", ""),
            subdirectory_extractor=self.options_panel.subdirectory_extractor(),
            subdirectory_playlist_title=self.options_panel.subdirectory_playlist_title(),
            category_folder=playlist_category,
        )
        template = naming_template or self.options_panel.current_outtmpl()
        group_id = self.queue_manager.new_group_id()
        playlist_quality_value = tab.quality_combo.currentText()
        preset_override = tab.preset_format_selector
        if self.options_panel.media_type() == "video" and self.options_panel.advanced_formats():
            info = tab.video_format_map.get(tab.quality_combo.currentText())
            height = info.get("height") if info else None
            playlist_quality_value = f"{height}p" if height else "Best"
        playlist_fps, playlist_vcodec, playlist_acodec = tab.friendly_filters()

        added = 0
        skipped_duplicate = 0
        skipped_unresolved = 0
        skipped_by_rules = 0
        # L21: precompute the (id -> index) map once so the per-item
        # lookup is O(1) instead of O(n) x2 (the previous code did both
        # `entry in list` and `list.index(entry)` for every entry — an
        # effective O(n²) over the playlist).
        original_entries = result.get("entries") or []
        entries_by_id = {
            entry.get("id"): idx
            for idx, entry in enumerate(original_entries, start=1)
            if entry.get("id")
        }
        # Item 2: reverse_order is honored here the same way as in
        # _enqueue_playlist_group - queue order flips, but
        # %(playlist_index) filenames use each entry's original index.
        reverse_order = bool(
            (self._pending_playlist_choices.get(tab.url) or {}).get("reverse_order")
        )
        indexed_entries = list(enumerate(entries, start=1))
        if reverse_order:
            indexed_entries.reverse()
        for index, entry in indexed_entries:
            video_url = resolve_entry_url(entry)
            if not video_url:
                skipped_unresolved += 1
                continue
            if not self._url_allowed(video_url):
                skipped_by_rules += 1
                continue
            title = entry.get("title") or "Untitled"
            # O(1) lookup; fallback to the enumerate index if the entry
            # has no id or was not present in the original playlist.
            item_index = entries_by_id.get(entry.get("id"), index)
            entry_template = resolve_outtmpl_for_entry(template, item_index)
            duplicate_action = self._duplicate_action(
                video_url, str(entry.get("id") or "") or None, title,
                playlist_folder, entry_template,
            )
            if duplicate_action == "skip":
                skipped_duplicate += 1
                continue
            if duplicate_action == "overwrite":
                reserved_title = self.queue_manager.reserve_exact_title(playlist_folder, title)
            elif duplicate_action == "anyway" and "%(title)s" not in entry_template:
                entry_template, reserved_title = self.queue_manager.reserve_unique_output_template(
                    playlist_folder, entry_template,
                )
            else:
                entry_template, reserved_title = self.queue_manager.reserve_unique_title(
                    playlist_folder, entry_template, title,
                    self.options_panel.avoid_overwrite() or duplicate_action == "anyway",
                )
            entry_template = self._distinct_by_video_id(entry_template, duplicate_action)
            options = self._build_base_options(playlist_folder, entry_template)
            if duplicate_action == "overwrite":
                options["overwrites"] = True
                options["continuedl"] = False
            options.update(self.options_panel.build_media_options(
                playlist_quality_value, audio_formats=None, format_selector_override=preset_override,
                fps=playlist_fps, vcodec=playlist_vcodec, acodec=playlist_acodec,
                max_vbr=tab.video_bitrate_limit,
            ))
            # See _enqueue_playlist_group: honor this batch's
            # "skip embed" choice on playlist-selected entries too.
            if getattr(self, "_skip_embed_this_batch", False):
                pps = options.get("postprocessors")
                if isinstance(pps, list):
                    options["postprocessors"] = [
                        pp for pp in pps if pp.get("key") != "EmbedThumbnail"
                    ]

            job = DownloadJob(
                url=video_url, options=options, title=title, folder=str(playlist_folder),
                group_id=group_id, website=result.get("website", "Unknown"),
                reserved_folder=str(playlist_folder), reserved_title=reserved_title,
                group_title=playlist_title, private=private,
                video_id=str(entry.get("id") or "") or None,
                download_settings=self._download_settings_snapshot(tab, playlist_folder),
                retry_policy=self.options_panel.retry_policy(),
                estimated_size_bytes=tab.estimate_size_bytes(
                    self.options_panel.media_type(),
                    self.options_panel.advanced_formats(),
                ),
            )
            # L21: same auto_start suppression as _enqueue_playlist_group.
            job.enqueue_with(self.queue_manager, auto_start=False)
            self._request_entry_thumbnail(video_url, entry)
            added += 1

        # L21: single scheduler kick after the whole batch is queued.
        if added:
            self.queue_manager._try_start_next()

        if skipped_duplicate or skipped_unresolved or skipped_by_rules:
            self.log(
                f"'{playlist_title}': skipped {skipped_duplicate} already-queued and "
                f"{skipped_unresolved} unresolvable and {skipped_by_rules} blocked video(s)."
            )
        if added == 0:
            self.log(f"'{playlist_title}': nothing new to queue.")
        return added

    def _enqueue_selected_playlist_video(self, tab: VideoTabWidget, result: dict,
                                         base_folder: Path, private: bool = False,
                                         naming_template: Optional[str] = None) -> int:
        choice = self._pending_playlist_choices.get(tab.url, {})
        entry = choice.get("entry")
        video_url = resolve_entry_url(entry) if entry else None
        if not video_url:
            self.log("Selected playlist video could not be resolved; nothing was queued.")
            return 0
        if not self._url_allowed(video_url):
            self.log(f"Selected playlist video blocked by URL host rules: {video_url}")
            return 0
        title = entry.get("title") or video_url
        folder = self._resolve_standalone_folder(
            base_folder, result.get("website", ""),
            category_folder=self._category_folder_for(result.get("info") or {}),
        )
        video_id = str(entry.get("id") or "") or result.get("video_id")
        template = naming_template or self.options_panel.current_outtmpl()
        playlist_entries = result.get("entries") or []
        entry_index = next(
            (index for index, candidate in enumerate(playlist_entries, start=1) if candidate is entry),
            None,
        )
        if entry_index is None:
            entry_index = next(
                (
                    index for index, candidate in enumerate(playlist_entries, start=1)
                    if entry.get("id") and str(candidate.get("id")) == str(entry.get("id"))
                ),
                1,
            )
        template = resolve_outtmpl_for_entry(template, entry_index)
        duplicate_action = self._duplicate_action(
            video_url, video_id, title, folder, template,
        )
        if duplicate_action == "skip":
            return 0
        options, reserved_folder, reserved_title = self._build_download_options(
            tab, folder, title, duplicate_action, outtmpl_override=template,
        )
        DownloadJob(
            url=video_url, options=options, title=title, folder=str(folder),
            website=result.get("website", "Unknown"), reserved_folder=reserved_folder,
            reserved_title=reserved_title, private=private, video_id=video_id,
            download_settings=self._download_settings_snapshot(tab, folder),
            retry_policy=self.options_panel.retry_policy(),
            estimated_size_bytes=tab.estimate_size_bytes(
                self.options_panel.media_type(),
                self.options_panel.advanced_formats(),
            ),
        ).enqueue_with(self.queue_manager)
        return 1
