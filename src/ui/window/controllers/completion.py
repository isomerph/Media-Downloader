"""Controller for the part of the window that was `CompletionMixin`."""

from PySide6.QtWidgets import (
    QMessageBox,
)

from core.base import (
    tr,
)
from ui.window.main_helpers import (
    _ThumbnailEmbedChoiceDialog,
)


class CompletionController:
    """Moved out of the window mixin of the same name; the window forwards to it."""

    def __init__(self, window):
        self._w = window

    def _on_queue_complete(self) -> None:
        action = str(self._w.settings.get("completion_action", "none") or "none").lower()
        if action not in ("sleep", "shutdown"):
            return
        try:
            delay = int(self._w.settings.get("completion_action_delay_seconds", 60) or 60)
        except (TypeError, ValueError):
            delay = 60
        self._w._completion_action_kind = action
        self._w._completion_action_remaining = max(10, delay)
        self._w._completion_action_timer.start()
        self._w._refresh_completion_banner()

    def _refresh_completion_banner(self) -> None:
        """Update (or create) the countdown banner."""
        if self._w._completion_action_kind == "sleep":
            title = tr("Queue complete - sleeping in {s}s", "MainWindow")
        else:
            title = tr("Queue complete - shutting down in {s}s", "MainWindow")
        message = title.format(s=self._w._completion_action_remaining)
        self._w._show_banner(
            "completion_action",
            "info",
            message,
            tr("Cancel", "MainWindow"),
            self._w._cancel_completion_action,
        )

    def _completion_still_valid(self, action: str) -> bool:
        """False when the countdown should be dropped: the user changed the
        completion action, or new work arrived since the queue finished."""
        current = str(self._w.settings.get("completion_action", "none") or "none").lower()
        if current != action:
            return False
        return not any(
            item.get("status") in ("Queued", "Downloading", "Verifying")
            for item in self._w.queue_manager.queue_items.values()
        )

    def _tick_completion_action(self) -> None:
        if not self._w._completion_still_valid(self._w._completion_action_kind):
            self._w._cancel_completion_action()
            return
        self._w._completion_action_remaining -= 1
        if self._w._completion_action_remaining <= 0:
            self._w._completion_action_timer.stop()
            self._w._dismiss_banner("completion_action")
            self._w._execute_completion_action()
            return
        self._w._refresh_completion_banner()

    def _cancel_completion_action(self) -> None:
        self._w._completion_action_timer.stop()
        self._w._completion_action_kind = ""
        self._w._completion_action_remaining = 0
        self._w._dismiss_banner("completion_action")
        self._w._toast(
            tr("Automatic action cancelled.", "MainWindow"),
            "info",
        )

    def _execute_completion_action(self) -> None:
        import platform
        import subprocess as _sp

        action = self._w._completion_action_kind
        self._w._completion_action_kind = ""
        if action not in ("sleep", "shutdown"):
            return
        if not self._w._completion_still_valid(action):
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
                self._w.log(f"Completion action: sleep ({system})")
            else:  # shutdown
                if system == "Windows":
                    _sp.Popen(["shutdown", "/s", "/t", "0"])
                elif system == "Darwin":
                    _sp.Popen(
                        [
                            "osascript",
                            "-e",
                            'tell app "System Events" to shut down',
                        ]
                    )
                else:
                    try:
                        _sp.Popen(["loginctl", "poweroff"])
                    except FileNotFoundError:
                        _sp.Popen(["systemctl", "poweroff"])
                self._w.log(f"Completion action: shutdown ({system})")
        except (OSError, FileNotFoundError) as exc:
            self._w.log(f"Completion action failed: {exc}")
            QMessageBox.warning(
                self._w,
                tr("Automatic action failed", "MainWindow"),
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
        from core.downloads.services import check_thumbnail_embed_compatibility

        action, reason = check_thumbnail_embed_compatibility(
            embed_thumb=self._w.options_panel.embed_thumb_in_file(),
            media_type=self._w.options_panel.media_type(),
            container=self._w.options_panel.container(),
            audio_format=self._w.options_panel.audio_format(),
            saved_choice=self._w.settings.get("thumbnail_webm_choice", ""),
        )
        if action == "ok":
            return True
        if action == "use_mkv":
            self._w._apply_thumbnail_embed_container_choice()
            return True
        if action == "skip_embed":
            self._w._skip_embed_this_batch = True
            return True
        # action == "ask"
        choice, remember = _ThumbnailEmbedChoiceDialog.ask(self._w, reason)
        if choice == "cancel":
            return False
        if remember:
            self._w.settings["thumbnail_webm_choice"] = choice
        if choice == "mkv":
            self._w._apply_thumbnail_embed_container_choice()
        elif choice == "skip":
            self._w._skip_embed_this_batch = True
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
        from core.downloads.services import detect_thumbnail_incompatibility

        return detect_thumbnail_incompatibility(
            media_type=self._w.options_panel.media_type(),
            container=self._w.options_panel.container(),
            audio_format=self._w.options_panel.audio_format(),
        )

    def _apply_thumbnail_embed_container_choice(self) -> None:
        """Switch the container combo to MKV (video) or Opus (audio)
        so the embed works. Called when the user picks "switch format"
        from the compatibility dialog, or when a saved "mkv" preference
        exists."""
        if self._w.options_panel.media_type() == "video":
            if self._w.options_panel.container_combo.currentText() in ("Auto", "WebM"):
                self._w.options_panel.container_combo.setCurrentText("MKV")
        else:
            if self._w.options_panel.audio_format_combo.currentData() in ("Auto", "WAV"):
                # Switch to a compatible lossy container. Opus preserves
                # the source quality 1:1 (the file is re-containerized,
                # not re-encoded) and needs mutagen, which is now a
                # declared dependency.
                idx = self._w.options_panel.audio_format_combo.findData("Opus")
                if idx >= 0:
                    self._w.options_panel.audio_format_combo.setCurrentIndex(idx)
