"""MiscMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

import os

from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMessageBox,
)

from core.base import (
    LOG_PATH,
    SPEED_LIMIT_OPTIONS,
    backup_config,
    load_settings,
    logger,
    save_settings,
    settings_diff,
    tr,
)
from core.utils import (
    parse_custom_headers,
)
from ui.queue_view.lists import _confirm_plain


class MiscMixin:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def _restore_settings_backup(self) -> None:
        from core.base import CONFIG_BACKUP_PATH, restore_config_backup

        if not CONFIG_BACKUP_PATH.exists():
            QMessageBox.information(
                self, tr("Restore Settings", "MainWindow"), tr("No settings backup was found yet.", "MainWindow")
            )
            return
        reply = QMessageBox.question(
            self,
            tr("Restore Settings", "MainWindow"),
            tr("Restore settings from the last backup? This will overwrite your current settings.", "MainWindow"),
        )
        if reply != QMessageBox.Yes:
            return
        if restore_config_backup():
            # Same reasoning as _import_settings: if the apply step
            # raises, don't leave self.settings pointing at the
            # restored file while some widgets still show the
            # pre-restore values — the user would see a mix on the
            # next save. The backup file itself is already in place
            # (that's what restore_config_backup did), so "kept" here
            # means "keep the restored file but don't persist a UI
            # snapshot that doesn't match it".
            try:
                self.settings = load_settings()
                self._apply_window_level_settings(self.settings)
            except Exception as error:  # noqa: BLE001
                logger.error(f"Failed to apply restored settings: {error}")
                QMessageBox.critical(
                    self,
                    tr("Restore Settings", "MainWindow"),
                    tr(
                        "The backup file was restored but couldn't be "
                        "fully applied (error: {err}). Restart the app "
                        "to load it cleanly, or import the backup "
                        "manually from Settings.",
                        "MainWindow",
                    ).format(err=error),
                )
                return
            self.log("Settings restored from backup.")
            QMessageBox.information(
                self, tr("Restore Settings", "MainWindow"), tr("Settings restored from backup.", "MainWindow")
            )
        else:
            QMessageBox.critical(
                self, tr("Restore Settings", "MainWindow"), tr("Could not restore settings from backup.", "MainWindow")
            )

    def _guard_settings(self) -> dict:
        settings = self.options_panel.current_settings_dict()
        return {
            "min_free_space_mb": settings.get("min_free_space_mb", 500),
            "duplicate_action": settings.get("duplicate_action", "Ask"),
        }

    def _on_duplicate_skipped(self, url: str, reason: str) -> None:
        if self._guard_settings()["duplicate_action"] == "Skip":
            return
        self._show_notification(
            tr("Already have this", "MainWindow"),
            f"{reason}: {url[:90]}. "
            + tr("Change 'When a link is already known' in Options to download it again.", "MainWindow"),
            False,
        )

    def _scan_rules(self) -> dict:
        settings = self.options_panel.current_settings_dict()
        return {
            "mode": settings.get("virus_scan", "Risky files"),
            "delete": bool(settings.get("virus_scan_delete", False)),
        }

    def _verification_rules(self) -> dict:
        from core.processing.media import verification_rules_from_settings

        return verification_rules_from_settings(self.options_panel.current_settings_dict())

    def _current_session_options(self) -> dict:
        options: dict = {}
        proxy = self.options_panel.proxy()
        if proxy:
            options["proxy"] = proxy
        user_agent = self.options_panel.user_agent()
        if user_agent:
            # M27.1: same fix as _build_base_options — re-injected on
            # restore via QueueManager.apply_session_options, so the
            # legacy "user_agent" key here was dead. Must merge into
            # http_headers, matching the shape yt-dlp actually reads.
            options.setdefault("http_headers", {})["User-Agent"] = user_agent
        # B1: Referer and custom headers also live under http_headers,
        # which is stripped from the saved queue state. Without this
        # re-injection a restored item (or a Retry of one) loses every
        # header the user configured. Must mirror the logic in
        # _build_base_options so a download behaves identically whether
        # it was queued in this session or restored.
        referer = self.options_panel.referer()
        if referer:
            options.setdefault("http_headers", {})["Referer"] = referer
        custom_headers = parse_custom_headers(self.options_panel.custom_headers())
        if custom_headers:
            options.setdefault("http_headers", {}).update(custom_headers)
        # source_address / force_ipv4 / force_ipv6 survive the queue-state
        # scrub, but the user may have changed them mid-session - reset
        # before applying the current value so a stale saved value can't
        # win. (Pop-then-set: an empty current value removes the stale one.)
        for _key in ("source_address", "force_ipv4", "force_ipv6"):
            options.pop(_key, None)
        force_ip = self.options_panel.force_ip_mode()
        if force_ip == "ipv4":
            options["force_ipv4"] = True
        elif force_ip == "ipv6":
            options["force_ipv6"] = True
        source_address = self.options_panel.source_address()
        if source_address:
            options["source_address"] = source_address
        options.update(self.options_panel.cookie_ydl_options())
        return options

    def _current_settings_dict(self) -> dict:
        d = dict(self.settings)
        d["dark_mode"] = self.dark_mode
        d["theme_mode"] = self.theme_mode
        # PART 2: layout direction.
        if hasattr(self, "layout_direction_combo"):
            d["ui_layout_direction"] = self.layout_direction_combo.currentData() or "auto"
        else:
            d["ui_layout_direction"] = self.settings.get("ui_layout_direction", "auto")
        # Item 13: always write ui_font_scale, even when the user has
        # never touched the combo. Without this, a fresh-install
        # settings file would never gain the key and the validation
        # fallback (100) would fire on every load.
        d["ui_font_scale"] = self.settings.get("ui_font_scale", 100)
        try:
            d["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
        except Exception:  # noqa: BLE001
            d["window_geometry"] = self.settings.get("window_geometry", "")
        d["last_page"] = self._current_page_name()
        d["folder"] = self.folder_edit.text()
        d["max_concurrent_downloads"] = self.queue_widget.concurrency_spin.value()
        d["speed_limit"] = (
            self.queue_widget.speed_limit_combo.currentText()
            if hasattr(self.queue_widget, "speed_limit_combo")
            else self.settings.get("speed_limit", SPEED_LIMIT_OPTIONS[0])
        )
        d["custom_speed"] = (
            self.queue_widget.custom_speed_edit.text()
            if hasattr(self.queue_widget, "custom_speed_edit")
            else self.settings.get("custom_speed", "")
        )
        d["max_concurrent_per_domain"] = self.queue_widget.per_domain_spin.value()
        d["scheduled_start"] = self.queue_widget.scheduled_start_edit.text()
        d["scheduled_start_at"] = self.queue_manager.get_schedule_target_iso()
        d["auto_check_ytdlp_updates"] = self._auto_update_action.isChecked()
        d["auto_check_app_updates"] = self._auto_app_update_action.isChecked()
        d["app_update_channel"] = self.settings.get("app_update_channel", "Stable")
        d["last_app_update_check"] = self.settings.get("last_app_update_check", "")
        d["clipboard_monitor"] = self.clipboard_monitor_check.isChecked()
        d["drop_zone_visible"] = self.drop_zone_check.isChecked()
        d["drop_zone_pos"] = self.settings.get("drop_zone_pos")
        d["api_enabled"] = self.api_check.isChecked()
        d["start_app_for_browser"] = self.start_for_browser_check.isChecked()
        d["api_port"] = int(self.settings.get("api_port", 8765) or 8765)
        d["private_mode"] = self.private_mode_check.isChecked()
        d["minimize_to_tray"] = bool(self.settings.get("minimize_to_tray", True))
        selected_profile = self.download_preset_combo.currentData() or ""
        d["download_profile_id"] = selected_profile.split(":", 1)[1] if selected_profile.startswith("custom:") else ""
        # Phase 5 item 7: persist folder-name edits from their widgets.
        if hasattr(self, "settings_video_folder_edit"):
            d["video_folder_name"] = self.settings_video_folder_edit.text().strip() or "Videos"
        if hasattr(self, "settings_audio_folder_edit"):
            d["audio_folder_name"] = self.settings_audio_folder_edit.text().strip() or "Audio"
        d["watch_folder_enabled"] = self.watch_folder_check.isChecked()
        d["watch_folder_path"] = self.watch_folder_edit.text()
        if hasattr(self, "pause_on_metered_check"):
            d["pause_on_metered"] = self.pause_on_metered_check.isChecked()
        if hasattr(self, "pause_on_battery_check"):
            d["pause_on_battery"] = self.pause_on_battery_check.isChecked()
        # Close-button behavior: persist the combo value.
        if hasattr(self, "close_behavior_combo"):
            d["close_behavior"] = self.close_behavior_combo.currentData() or "tray_always"
            d["minimize_to_tray"] = d["close_behavior"] != "quit"
        # Phase 5 items 1, 2, 8: persist new settings from widgets.
        if hasattr(self, "completion_action_combo"):
            d["completion_action"] = self.completion_action_combo.currentData() or "none"
        if hasattr(self, "completion_delay_spin"):
            d["completion_action_delay_seconds"] = self.completion_delay_spin.value()
        # bandwidth_schedules and per_site_speed_limits are edited by
        # their dialogs directly into self.settings; just re-emit them
        # so the round trip through persistence includes them.
        d["bandwidth_schedules"] = self.settings.get("bandwidth_schedules", [])
        d["per_site_speed_limits"] = self.settings.get("per_site_speed_limits", {})
        d["per_site_request_delay_ms"] = self.settings.get("per_site_request_delay_ms", {})
        # Phase 7 item 11: persist webhook fields from their widgets.
        if hasattr(self, "webhook_url_edit"):
            d["webhook_url"] = self.settings.get("webhook_url", "")
        if hasattr(self, "_webhook_event_checks"):
            d["webhook_events"] = [key for key, check in self._webhook_event_checks.items() if check.isChecked()]
        d["notify_on_complete"] = self.queue_manager.notify_on_complete
        d["notify_only_when_all_done"] = self.queue_manager.notify_only_when_all_done
        # Items 51, 52: persist new toggles from their widgets.
        if hasattr(self, "categorize_enabled_check"):
            d["categorize_enabled"] = self.categorize_enabled_check.isChecked()
            from core.base import DEFAULT_CATEGORY_FOLDERS

            for cat_key, edit in self._category_folder_edits.items():
                text = edit.text().strip()
                d[f"category_folder_{cat_key}"] = text or (DEFAULT_CATEGORY_FOLDERS.get(cat_key, cat_key.capitalize()))
        if hasattr(self, "_aux_subfolder_checks"):
            for aux_key, check in self._aux_subfolder_checks.items():
                d[f"aux_subfolder_{aux_key}"] = check.isChecked()
        d.update(self.options_panel.current_settings_dict())
        return d

    def _export_settings(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Settings", "ytdlp_gui_settings_export.json", "JSON (*.json)"
        )
        if not path:
            return
        data = self._current_settings_dict()
        reply = QMessageBox.question(
            self,
            tr("Export Settings", "MainWindow"),
            tr(
                "Include private items (webhook URL, proxy, referer, custom headers, raw yt-dlp options and the "
                "post-download command)?\n\nChoose No to share the file safely; those items stay out of it.",
                "MainWindow",
            ),
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.No,
        )
        if reply == QMessageBox.Cancel:
            return
        if reply != QMessageBox.Yes:
            from core.base import _DOWNLOAD_SETTINGS_SECRET_KEYS

            for key in set(_DOWNLOAD_SETTINGS_SECRET_KEYS) | {"proxy_password", "proxy_username", "api_token"}:
                data.pop(key, None)
            rules = data.get("post_download_rules")
            if isinstance(rules, list):
                # archive passwords and commands are private too
                data["post_download_rules"] = [
                    {k: v for k, v in r.items() if k not in ("passwords", "command")} if isinstance(r, dict) else r
                    for r in rules
                ]
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            import json

            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, path)
            self.log(f"Settings exported to {path}")
        except (OSError, TypeError, ValueError) as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            QMessageBox.critical(self, tr("Export Settings", "MainWindow"), str(e))

    def _import_settings(self) -> None:
        from core.base import validate_settings

        path, _ = QFileDialog.getOpenFileName(self, "Import Settings", "", "JSON (*.json);;All files (*)")
        if not path:
            return
        try:
            import json

            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            QMessageBox.critical(self, tr("Import Settings", "MainWindow"), str(e))
            return
        if not isinstance(raw, dict):
            QMessageBox.critical(
                self,
                tr("Import Settings", "MainWindow"),
                tr("That file doesn't look like an exported settings file.", "MainWindow"),
            )
            return

        current = self._current_settings_dict()
        merged = validate_settings(raw, base=current)

        risky_command = (merged.get("post_download_command") or "").strip()
        current_command = (current.get("post_download_command") or "").strip()
        if risky_command and risky_command != current_command:
            keep = _confirm_plain(
                self,
                tr("Import Settings - Command Found", "MainWindow"),
                tr(
                    "This settings file includes a post-download command:\n\n"
                    "    {command}\n\n"
                    "Once kept, this command is saved to your settings and runs on "
                    "your computer after every successful download until you change "
                    "or clear it in Settings.\n\n"
                    "Only keep it if you trust where this settings file came from.\n\n"
                    "Keep this command?",
                    "MainWindow",
                ).format(command=risky_command),
            )
            if not keep:
                merged["post_download_command"] = current_command
                self.log("Import Settings: discarded post-download command from imported file (not confirmed).")

        # I1: same confirmation gate for the webhook URL. A webhook
        # silently imported from an untrusted settings file starts
        # POSTing every finished download's title and success flag to
        # that URL - it's the same class of supply-chain risk as an
        # imported command, and the export path already strips it so
        # a hand-made file is the only way it can arrive. Prompt
        # before accepting, and also clear webhook_events when the
        # URL is rejected (events are meaningless without a URL and
        # would silently re-enable on a future import if left set).
        risky_webhook = (merged.get("webhook_url") or "").strip()
        current_webhook = (current.get("webhook_url") or "").strip()
        if risky_webhook and risky_webhook != current_webhook:
            keep = _confirm_plain(
                self,
                tr("Import Settings - Webhook URL Found", "MainWindow"),
                tr(
                    "This settings file includes a webhook URL:\n\n"
                    "    {url}\n\n"
                    "Once kept, every finished download's title and "
                    "success flag is POSTed to that URL (private "
                    "downloads are excluded). If you don't recognise "
                    "this URL, a settings file from someone else could "
                    "be exfiltrating your download history.\n\n"
                    "Only keep it if you trust where this settings file "
                    "came from.\n\n"
                    "Keep this webhook URL?",
                    "MainWindow",
                ).format(url=risky_webhook),
            )
            if not keep:
                merged["webhook_url"] = current_webhook
                merged["webhook_events"] = list(current.get("webhook_events", []))
                self.log("Import Settings: discarded webhook URL from imported file (not confirmed).")

        # Raw yt-dlp flags can hold --exec, and an after-download rule can run a program: the same risk as the
        # command above, so the same confirmation. Declining keeps the current values.
        def _rule_commands(settings: dict) -> set:
            return {
                str(r.get("command", "")).strip()
                for r in (settings.get("post_download_rules") or [])
                if isinstance(r, dict) and r.get("action") == "command" and str(r.get("command", "")).strip()
            }

        new_commands = _rule_commands(merged) - _rule_commands(current)
        new_raw = (merged.get("raw_ydl_options") or "").strip()
        raw_changed = bool(new_raw) and new_raw != (current.get("raw_ydl_options") or "").strip()
        if new_commands or raw_changed:
            shown = "\n".join(f"    {c}" for c in sorted(new_commands))
            if raw_changed:
                shown += ("\n" if shown else "") + f"    yt-dlp options: {new_raw[:300]}"
            keep = _confirm_plain(
                self,
                tr("Import Settings - Commands Found", "MainWindow"),
                tr(
                    "This settings file adds things that can run programs on your computer:\n\n{items}\n\n"
                    "Only keep them if you trust where this settings file came from.\n\nKeep them?",
                    "MainWindow",
                ).format(items=shown),
            )
            if not keep:
                if new_commands:
                    merged["post_download_rules"] = list(current.get("post_download_rules") or [])
                if raw_changed:
                    merged["raw_ydl_options"] = current.get("raw_ydl_options", "")
                self.log("Import Settings: discarded commands and raw options from the imported file (not confirmed).")

        diff = settings_diff(current, merged)
        if not diff:
            self._toast(
                tr("Nothing to change - the imported file matches your current settings.", "MainWindow"),
                "info",
            )
            return

        def _short(value, limit: int = 60) -> str:
            text = value if isinstance(value, str) else repr(value)
            text = text.replace("\n", " ")
            return text if len(text) <= limit else text[: limit - 1] + "\u2026"

        max_rows = 25
        rows = [f"  \u2022 {key}: {_short(old)} \u2192 {_short(new)}" for key, old, new in diff[:max_rows]]
        if len(diff) > max_rows:
            rows.append(tr("  \u2026 and {count} more change(s).", "MainWindow").format(count=len(diff) - max_rows))

        message = tr(
            "The imported file would change {count} setting(s):\n\n{rows}",
            "MainWindow",
        ).format(count=len(diff), rows="\n".join(rows))
        if not _confirm_plain(
            self,
            tr("Confirm Settings Import", "MainWindow"),
            message + "\n\n" + tr("Apply these changes?", "MainWindow"),
        ):
            return

        # Apply the merged settings. If the apply step raises
        # partway through — a widget removed in a future refactor,
        # a value the widget refuses, an exception from the panel's
        # own apply_settings — we must not leave self.settings set
        # to the imported state while only some widgets reflect it:
        # _current_settings_dict on the next save would write a mix
        # of imported and pre-import values, and the user would
        # think the import succeeded. Roll back to `current` so
        # what's on disk matches what the widgets show.
        previous_settings = current
        try:
            self.settings = merged
            self._apply_window_level_settings(self.settings)
        except Exception as error:  # noqa: BLE001
            self.settings = previous_settings
            try:
                self._apply_window_level_settings(self.settings)
            except Exception as rollback_error:  # noqa: BLE001
                logger.error(f"Settings rollback after failed import also failed: {rollback_error}")
            QMessageBox.critical(
                self,
                tr("Import Settings", "MainWindow"),
                tr(
                    "The imported settings couldn't be fully applied "
                    "(error: {err}). Your previous settings have been "
                    "kept.",
                    "MainWindow",
                ).format(err=error),
            )
            return
        self.log(f"Settings imported from {path} ({len(diff)} change(s)).")

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------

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

    def _should_hide_to_tray(self) -> bool:
        """Decide whether the X button should hide to tray or quit.

        Centralized so the decision is testable and so closeEvent has
        exactly one branch to reason about. Three inputs:

          * Is a tray available at all? (No tray → must quit.)
          * Is this an explicit quit request? (File → Exit / tray Exit
            sets `_force_exit`, which always wins.)
          * What does the user's close_behavior setting say?

        close_behavior:
          * "tray_always"   → always hide (the pre-existing behavior).
          * "tray_if_active" → hide only if the queue has unfinished
            work (Queued / Downloading / Verifying / Paused / Failed-
            with-retry-pending). Otherwise quit, so a user with an
            empty queue doesn't accumulate tray icons.
          * "quit"          → always quit (still shows the active-
            downloads confirmation if any are running).
        """
        if self._tray_icon is None:
            return False
        if self._force_exit:
            return False
        behavior = self.settings.get("close_behavior", "tray_always")
        if behavior == "quit":
            return False
        if behavior == "tray_if_active":
            torrents = self._torrent_activity()
            return self.queue_manager.has_unfinished_work() or bool(torrents["active"] or torrents["queued"])
        # "tray_always" and any unrecognized value (which validate_settings
        # wouldn't actually produce, but defensive).
        return True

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
                pass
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
