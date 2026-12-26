"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.misc; this mixin forwards to it."""

from PySide6.QtWidgets import (
    QApplication,
    QMessageBox,
)

from core.base import (
    LOG_PATH,
    backup_config,
    logger,
    save_settings,
    tr,
)
from core.system import suppressed
from ui.window.controllers.misc import MiscController


class MiscMixin:
    def changeEvent(self, event) -> None:
        """Deliberately does NOT hide to tray on minimize.

        The previous implementation hid the window whenever
        `isMinimized()` became True. Qt reports that state for *every*
        minimize path - the minimize button, a click on the taskbar
        icon, `Win+Down`, and programmatic minimize - so "the user
        clicked the minimize button" and "the user clicked the
        taskbar icon" were indistinguishable from inside this handler,
        and both hid the window entirely (removing it from the
        taskbar).

        That's not what the `minimize_to_tray` setting means. The
        onboarding text reads "Minimize to the system tray when I
        *close* the window" and the tooltip says "the X button" -
        both describe close-to-tray, not minimize-to-tray. `closeEvent`
        below already implements that. This method is now a pure
        passthrough: minimize behaves normally (window stays on the
        taskbar, one click on the taskbar icon restores it), and only
        the X button hides the app to the tray.
        """
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        if self._should_hide_to_tray():
            event.ignore()
            self.hide()
            return
        active = self.queue_manager.active_count + self._torrent_activity()["active"]
        if active > 0:
            reply = QMessageBox.question(
                self,
                tr("Downloads Still Running", "MainWindow"),
                tr(
                    "{count} download(s) are still running.\n\n"
                    "Quit and stop them? Progress so far is kept on disk and "
                    "the queue state records them as Paused, so they can be "
                    "resumed next time the app starts.",
                    "MainWindow",
                ).format(count=active),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                # If this close was triggered by _exit_application (which
                # set _force_exit=True) and the user just declined to
                # quit, reset the flag so the next X-button click goes
                # back to normal minimize-to-tray behavior instead of
                # re-asking the same question. Without this, one cancelled
                # "Exit" turned every future X-click into a "quit?"
                # prompt.
                self._force_exit = False
                return
        shutdown_saved = True
        try:
            drained = self.queue_manager.shutdown(graceful_timeout_ms=5000)
            if active and not drained:
                self.log(
                    "Shutdown: one or more downloads didn't stop within 5s. "
                    "Partial files are left as-is; the queue state records "
                    "them as Paused so they can be resumed next launch."
                )

            # L17: flush any debounced history write before saving
            # settings. Otherwise a burst of completions right before
            # exit could leave the last few entries unsaved.
            try:
                self.history_widget.flush_pending_save()
            except Exception as error:  # noqa: BLE001
                logger.error(f"Error flushing history on exit: {error}")

            if not save_settings(self._current_settings_dict()):
                QMessageBox.warning(
                    self,
                    tr("Settings Not Saved", "MainWindow"),
                    tr(
                        "Your settings couldn't be saved (disk full, permissions, or a similar "
                        "issue - see {log_path} for details). The app will still close, but "
                        "your changes from this session may not be there next time.",
                        "MainWindow",
                    ).format(log_path=LOG_PATH),
                )
            if not self.queue_manager.save_state():
                logger.error("The queue state could not be saved on exit")
                shutdown_saved = False
            backup_config()
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error during shutdown: {e}")
            shutdown_saved = False
        try:
            if hasattr(self, "torrents_page"):
                self.torrents_page.shutdown()  # saves every torrent's progress
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error stopping torrents on exit: {e}")
        # Record a clean exit so the next launch skips the crash-recovery
        # dialog - but only when the save worked; after a failed save the
        # stale queue file should still trigger recovery next time.
        if shutdown_saved:
            try:
                from core.base import mark_session_clean

                mark_session_clean()
            except Exception:  # noqa: BLE001
                suppressed.note()
        super().closeEvent(event)

        # With a tray icon present, _setup_tray calls
        # setQuitOnLastWindowClosed(False) so Qt doesn't exit the event
        # loop when the last window closes - the process would otherwise
        # stay alive with only a tray icon and the single-instance lock
        # would block a relaunch. Without this explicit quit(), turning
        # "Minimize to tray" off didn't actually make the X button quit
        # the app the way the onboarding tooltip promises; it just
        # closed the window and left the process running.
        #
        # Idempotent: if the tray isn't available (and Qt's default
        # quitOnLastWindowClosed is still True), the event loop would
        # have quit on its own; this call is a harmless no-op in that
        # case. If the user cancelled the "downloads still running"
        # prompt above, we never reach this line.
        QApplication.quit()

    @property
    def _misc(self):
        ctrl = self.__dict__.get("__misc_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__misc_ctrl"] = MiscController(self)
        return ctrl

    def _restore_settings_backup(self):
        return self._misc._restore_settings_backup()

    def _guard_settings(self):
        return self._misc._guard_settings()

    def _on_duplicate_skipped(self, url, reason):
        return self._misc._on_duplicate_skipped(url, reason)

    def _scan_rules(self):
        return self._misc._scan_rules()

    def _verification_rules(self):
        return self._misc._verification_rules()

    def _current_session_options(self):
        return self._misc._current_session_options()

    def _current_settings_dict(self):
        return self._misc._current_settings_dict()

    def _export_settings(self):
        return self._misc._export_settings()

    def _import_settings(self):
        return self._misc._import_settings()

    def _should_hide_to_tray(self):
        return self._misc._should_hide_to_tray()
