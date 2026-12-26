"""yt-dlp and app self-update checks.

Split out of main_parts.py; everything here is still importable from main_parts."""

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QMessageBox,
)

from core.base import (
    APP_NAME,
    APP_UPDATE_CHANNELS,
    APP_UPDATE_CHECK_INTERVAL_SECONDS,
    __version__,
    tr,
)
from core.downloads.workers import quick_pool
from core.safe import ascii_digits
from core.utils import (
    app_update_repo_configured,
)
from ui.system.tools import run_in_background

_ascii_digits = ascii_digits  # shared helper in core/safe.py


class UpdateController:
    """UpdateCheckMixin turned into a controller."""

    def __init__(self, window):
        self._w = window

    def _build_update_actions(self) -> None:
        """Phase 2: construct every update-related QAction and keep them
        on self.

        Split out of _build_update_menu so a future Settings page (Phase
        5) can add the *same* QAction objects to a different container
        without rebuilding them. Must be called once from
        DownloaderWindow.__init__ *before* _build_menu, otherwise
        _build_update_menu has nothing to add."""
        self._w._check_ytdlp_action = QAction(
            tr("Check for yt-dlp Update...", "MenuBar"),
            self._w,
            triggered=lambda: self._check_ytdlp_update(silent=False),
        )
        self._w._auto_update_action = QAction(
            tr("Auto-check for yt-dlp updates daily", "MenuBar"),
            self._w,
            checkable=True,
        )
        self._w._auto_update_action.setChecked(self._w.settings.get("auto_check_ytdlp_updates", True))
        self._w._auto_update_action.toggled.connect(self._on_auto_update_toggled)

        self._w._check_app_update_action = QAction(
            f"Check for {APP_NAME} Update...",
            self._w,
            triggered=lambda: self._check_app_update(silent=False),
        )
        self._w._auto_app_update_action = QAction(
            f"Auto-check for {APP_NAME} updates daily",
            self._w,
            checkable=True,
        )
        self._w._auto_app_update_action.setChecked(self._w.settings.get("auto_check_app_updates", True))
        self._w._auto_app_update_action.toggled.connect(self._on_auto_app_update_toggled)

        self._w._restore_version_action = QAction(
            tr("Go back to the previous version...", "MenuBar"),
            self._w,
            triggered=self._restore_previous_version,
        )
        self._w._app_update_channel_group = QActionGroup(self._w)
        self._w._app_update_channel_group.setExclusive(True)
        self._w._app_update_channel_actions = {}
        for channel in APP_UPDATE_CHANNELS:
            action = QAction(channel, self._w, checkable=True)
            action.setChecked(self._w.settings.get("app_update_channel", "Stable") == channel)
            action.triggered.connect(lambda _checked, c=channel: self._on_app_update_channel_changed(c))
            self._w._app_update_channel_group.addAction(action)
            self._w._app_update_channel_actions[channel] = action

    def _build_update_menu(self, help_menu) -> None:
        """Populate Help with the pre-built update actions. Called from
        DownloaderWindow._build_menu(), which runs *after*
        _build_update_actions()."""
        help_menu.addAction(self._w._check_ytdlp_action)
        help_menu.addAction(self._w._auto_update_action)
        help_menu.addSeparator()
        help_menu.addAction(self._w._check_app_update_action)
        help_menu.addAction(self._w._auto_app_update_action)
        help_menu.addAction(self._w._restore_version_action)
        channel_menu = help_menu.addMenu("Update Channel")
        for action in self._w._app_update_channel_actions.values():
            channel_menu.addAction(action)

    def _on_auto_update_toggled(self, checked: bool) -> None:
        self._w.settings["auto_check_ytdlp_updates"] = checked

    def _maybe_auto_check_ytdlp_update(self) -> None:
        if not self._w._auto_update_action.isChecked():
            return
        last = self._w.settings.get("last_ytdlp_update_check", "")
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
        self._w.settings["last_ytdlp_update_check"] = datetime.now().isoformat()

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

        proxy = self._w.options_panel.proxy()  # read on the GUI thread; the worker must not touch widgets

        def worker():
            import json

            from core.utils import build_proxy_opener

            opener = build_proxy_opener(proxy)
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
                    self._w.log(f"yt-dlp update check: on_success callback failed: {e}")
            self._show_update_result(current, latest, silent)

        def on_error(err):
            # Log the failure regardless of "silent" - a network error on
            # an auto-check used to be completely invisible (no dialog,
            # no log line), so a user whose daily check was quietly
            # failing had no way to find out. (M4)
            self._w.log(f"yt-dlp update check failed: {err}")
            if not silent:
                QMessageBox.critical(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=err),
                )

        run_in_background(worker, on_done=on_done, on_error=on_error, pool=quick_pool)

    def _show_update_result(self, current: str, latest, silent: bool = False) -> None:
        from core.utils import parse_version

        if not latest:
            if not silent:
                QMessageBox.information(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't determine the latest version.", "MainWindow"),
                )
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
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("yt-dlp is up to date ({version}).", "MainWindow").format(version=current),
                )
            return

        self._w.log(f"yt-dlp {latest} is available (you have {current}).")
        if silent:
            self._w._show_notification(
                tr("yt-dlp Update Available", "MainWindow"),
                tr("Version {latest} is available.", "MainWindow").format(latest=latest),
                True,
            )
            return
        reply = QMessageBox.question(
            self._w,
            tr("Update Available", "MainWindow"),
            tr("yt-dlp {latest} is available (you have {current}).\n\nUpdate now?", "MainWindow").format(
                latest=latest, current=current
            ),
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
        import subprocess
        import sys as _sys

        from core.utils import find_bundled_ytdlp

        if getattr(_sys, "frozen", False):
            bundled = find_bundled_ytdlp()
            if bundled is None:
                QMessageBox.information(
                    self._w,
                    tr("Update", "MainWindow"),
                    tr(
                        "yt-dlp is bundled into this packaged build, so it "
                        "can't be updated on its own.\n\n"
                        "Download the latest release of {app} to get the "
                        "newest yt-dlp.",
                        "MainWindow",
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
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=180,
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
                        self._w,
                        tr("Update", "MainWindow"),
                        tr("yt-dlp updated. Restart the app to use the new version.", "MainWindow"),
                    )
                else:
                    tail = output.strip()[-800:] or "(no output)"
                    QMessageBox.critical(
                        self._w,
                        tr("Update Failed", "MainWindow"),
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
                self._w.log(f"yt-dlp update failed unexpectedly: {err}")
                QMessageBox.critical(
                    self._w,
                    tr("Update Failed", "MainWindow"),
                    tr("Couldn't update yt-dlp:\n\n{error}", "MainWindow").format(error=err),
                )

            run_in_background(worker, on_done=on_done, on_error=on_error, pool=quick_pool)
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
                        getattr(_ytdlp, "version", None),
                        "__version__",
                        None,
                    )
                except Exception:  # noqa: BLE001
                    current = None
                if current:
                    self._w.log(f"yt-dlp updated to {current}.")
                QMessageBox.information(
                    self._w,
                    tr("Update", "MainWindow"),
                    tr(
                        "yt-dlp updated{to}. Restart the app to use the new version.",
                        "MainWindow",
                    ).format(
                        to=f" to {current}" if current else "",
                    ),
                )
                return

            # Failure: try to name the cause from the stderr tail.
            tail = stderr_tail or "(no stderr captured)"
            self._w.log(f"yt-dlp update failed. pip stderr (tail):\n{tail}")
            if tail.startswith("The new yt-dlp"):
                reason, tail = tail, "-"
            elif "externally-managed-environment" in tail.lower():
                reason = tr(
                    "This Python installation is externally managed (PEP "
                    "668), so pip refuses to install packages into it. "
                    "Install yt-dlp inside a virtual environment (python "
                    "-m venv), or use pipx to manage it, then re-run this "
                    "check.",
                    "MainWindow",
                )
            elif "no matching distribution" in tail.lower():
                reason = tr(
                    "PyPI doesn't have a yt-dlp release that matches this Python version, or the network is offline.",
                    "MainWindow",
                )
            elif "could not find a version" in tail.lower():
                reason = tr(
                    "PyPI couldn't be reached, or no compatible yt-dlp release was found.",
                    "MainWindow",
                )
            else:
                reason = tr("pip exited with an error.", "MainWindow")

            QMessageBox.critical(
                self._w,
                tr("Update Failed", "MainWindow"),
                tr(
                    "Couldn't update yt-dlp.\n\n{reason}\n\nLast part of pip's output:\n{tail}",
                    "MainWindow",
                ).format(reason=reason, tail=tail),
            )

        def on_error(err):
            self._w.log(f"yt-dlp update failed: {err}")
            QMessageBox.critical(
                self._w,
                tr("Update Failed", "MainWindow"),
                tr("Couldn't update yt-dlp:\n\n{error}", "MainWindow").format(error=err),
            )

        run_in_background(worker, on_done=on_done, on_error=on_error, pool=quick_pool)

    def _on_auto_app_update_toggled(self, checked: bool) -> None:
        self._w.settings["auto_check_app_updates"] = checked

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
        self._w.settings["app_update_channel"] = channel
        if hasattr(self._w, "_general_channel_combo"):
            combo = self._w._general_channel_combo
            if combo.currentText() != channel:
                combo.blockSignals(True)
                combo.setCurrentText(channel)
                combo.blockSignals(False)
        if hasattr(self._w, "_app_update_channel_actions"):
            for name, action in self._w._app_update_channel_actions.items():
                wanted = name == channel
                if action.isChecked() != wanted:
                    action.blockSignals(True)
                    action.setChecked(wanted)
                    action.blockSignals(False)

    def _maybe_auto_check_app_update(self) -> None:
        if not app_update_repo_configured():
            return
        if not self._w._auto_app_update_action.isChecked():
            return
        last = self._w.settings.get("last_app_update_check", "")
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
        self._w.settings["last_app_update_check"] = datetime.now().isoformat()

    def _check_app_update(self, silent: bool = False, on_success: Callable[[], None] | None = None) -> None:
        from core.utils import check_app_update

        if not app_update_repo_configured():
            if not silent:
                QMessageBox.information(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("{app} update checking isn't configured yet (no release repo set).", "MainWindow").format(
                        app=APP_NAME
                    ),
                )
            return

        channel = self._w.settings.get("app_update_channel", "Stable")
        current = __version__
        proxy = self._w.options_panel.proxy()  # read on the GUI thread; the worker must not touch widgets

        def worker():
            # check_app_update returns a typed result dict instead of
            # Optional[dict] (M4) - the run_in_background on_error path
            # is reserved for genuinely unexpected exceptions.
            return check_app_update(current, channel, proxy=proxy)

        def on_done(result):
            # L26: fire on_success only when the check actually
            # completed. "error" means we couldn't tell — network down,
            # GitHub API unreachable, malformed response — and the
            # 24-hour window must not start. Same shape as the yt-dlp
            # path's on_success handling; a non-dict result (which
            # shouldn't happen but is possible if the worker returns
            # garbage) is treated the same as an error: don't stamp.
            if (
                on_success is not None
                and isinstance(result, dict)
                and result.get("status") in ("up_to_date", "update_available")
            ):
                try:
                    on_success()
                except Exception as e:  # noqa: BLE001
                    self._w.log(f"{APP_NAME} update check: on_success callback failed: {e}")
            self._show_app_update_result(current, result, silent)

        def on_error(err):
            self._w.log(f"{APP_NAME} update check failed unexpectedly: {err}")
            if not silent:
                QMessageBox.critical(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=err),
                )

        run_in_background(worker, on_done=on_done, on_error=on_error, pool=quick_pool)

    def _show_app_update_result(self, current: str, result: dict | None, silent: bool = False) -> None:
        from core.utils import parse_version

        if not isinstance(result, dict):
            self._w.log(f"{APP_NAME} update check returned an unexpected result: {result!r}")
            if not silent:
                QMessageBox.critical(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates.", "MainWindow"),
                )
            return

        status = result.get("status")

        if status == "error":
            message = result.get("error") or tr("Unknown error", "MainWindow")
            self._w.log(f"{APP_NAME} update check failed: {message}")
            if not silent:
                QMessageBox.critical(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=message),
                )
            return

        if status == "up_to_date":
            if not silent:
                QMessageBox.information(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("{app} is up to date ({version}).", "MainWindow").format(app=APP_NAME, version=current),
                )
            return

        if status == "update_available":
            release = result.get("release") or {}
            if parse_version(release.get("version", "")) <= parse_version(current):
                if not silent:
                    QMessageBox.information(
                        self._w,
                        tr("Update Check", "MainWindow"),
                        tr("{app} is up to date ({version}).", "MainWindow").format(app=APP_NAME, version=current),
                    )
                return

            self._w.log(f"{APP_NAME} {release.get('version')} is available (you have {current}).")
            if silent:
                self._w._show_notification(
                    tr("App Update Available", "MainWindow"),
                    tr("{app} {version} is available.", "MainWindow").format(
                        app=APP_NAME,
                        version=release.get("version", ""),
                    ),
                    True,
                )
                return
            self._offer_app_update(current, release)
            return

        self._w.log(f"{APP_NAME} update check returned an unexpected status: {status!r}")
        if not silent:
            QMessageBox.critical(
                self._w,
                tr("Update Check", "MainWindow"),
                tr("Couldn't check for updates.", "MainWindow"),
            )

    def _offer_app_update(self, current: str, release: dict) -> None:
        """Show the update-available dialog and, if the user picks
        "Download & Install", hand the asset URL and (optional) expected
        checksum to _run_app_update."""
        notes = release.get("notes", "") or ""
        if len(notes) > 600:
            notes = notes[:600] + "..."
        box = QMessageBox(self._w)
        box.setTextFormat(Qt.PlainText)
        box.setWindowTitle(tr("Update Available", "MainWindow"))
        box.setText(
            tr("{app} {version} is available (you have {current}).", "MainWindow").format(
                app=APP_NAME,
                version=release.get("version", "?"),
                current=current,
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
            if release.get("html_url"):
                self._w._open_url_in_browser(release["html_url"])  # only http(s) addresses reach the system
        elif install_btn is not None and clicked is install_btn:
            self._run_app_update(release["asset_url"], release.get("expected_sha256"), release.get("signature", ""))

    def _restore_previous_version(self) -> None:
        from core.utils import get_app_install_dir, list_app_backups, restore_app_backup

        app_dir = get_app_install_dir()
        backups = list_app_backups(app_dir)
        if not backups:
            QMessageBox.information(
                self._w,
                tr("Previous version", "MainWindow"),
                tr("No earlier version is saved. A copy is kept each time the app updates itself.", "MainWindow"),
            )
            return
        newest = backups[0]
        reply = QMessageBox.question(
            self._w,
            tr("Previous version", "MainWindow"),
            tr(
                "Go back to the version from before the update of {when}?\n\n"
                "Your downloads and settings are not touched. The files being replaced are saved first, so you can "
                "switch forward again the same way. The app must be restarted afterwards.",
                "MainWindow",
            ).format(when=newest["when"]),
        )
        if reply != QMessageBox.Yes:
            return
        ok, message = restore_app_backup(app_dir, newest["name"])
        (QMessageBox.information if ok else QMessageBox.critical)(
            self._w, tr("Previous version", "MainWindow"), message
        )

    def _run_app_update(self, asset_url: str, expected_sha256: str | None = None, signature: str = "") -> None:
        from core.utils import download_and_apply_app_update, get_app_install_dir

        if expected_sha256 and signature == "verified":
            verification_note = tr(
                "The release's checksums carry a valid signature from this project's release workflow, and the "
                "download will be checked against them before anything is installed.",
                "MainWindow",
            )
        elif expected_sha256:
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
            self._w,
            tr("Install Update", "MainWindow"),
            tr(
                "This will download the update and overwrite the app's files "
                "(a backup of what's replaced is kept in a 'backups' folder next "
                "to the app). {note}\n\n"
                "The app will need to be restarted afterward.\n\nContinue?",
                "MainWindow",
            ).format(note=verification_note),
        )
        if reply != QMessageBox.Yes:
            return

        # get_app_install_dir, not get_base_path: an update written
        # into _MEIPASS on a one-file build would vanish with the
        # temp extraction directory before the user reopened the app.
        app_dir = get_app_install_dir()
        proxy = self._w.options_panel.proxy()  # read on the GUI thread; the worker must not touch widgets

        def worker():
            return download_and_apply_app_update(
                asset_url,
                app_dir,
                expected_sha256,
                proxy=proxy,
            )

        def on_done(result):
            ok, msg = result
            if ok:
                QMessageBox.information(
                    self._w,
                    tr("Update Installed", "MainWindow"),
                    tr("{msg}\n\nPlease restart {app}.", "MainWindow").format(msg=msg, app=APP_NAME),
                )
            else:
                QMessageBox.critical(self._w, tr("Update Failed", "MainWindow"), msg)

        run_in_background(worker, on_done=on_done)
