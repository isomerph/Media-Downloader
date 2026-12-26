"""EventsMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

import os
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QMessageBox,
)

from core.base import (
    RETRY_POLICY_KEYS,
    SPEED_LIMIT_OPTIONS,
    logger,
    tr,
)
from core.downloads.queue_manager import DownloadJob, QueueManager
from core.downloads.workers import quick_pool
from core.history.history_entry import HistoryEntry
from core.processing import media as raw_options
from core.system import dependency_install
from core.utils import (
    run_dependency_checks,
)
from ui.dialogs.dialogs import (
    DependencyDialog,
    summarize_dependency_results,
)
from ui.system.tools import run_in_background
from ui.window.main_parts import _extract_mdu_scheme_url
from ui.window.main_support import _MAX_URL_FILE_BYTES, _clone_safe_options


class EventsController:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def __init__(self, window):
        self._w = window

    def _handle_cli_args(self, args: list, show_page: bool = True) -> None:
        """Item 57: process command-line arguments (file paths and URLs).

        Called from main() with sys.argv[1:] after the window is up
        and the event loop is running. Handles three argument kinds:

          * http/https URLs - inserted directly into the URL box
          * text files (.txt, .urls, .list) - URLs extracted and inserted
          * job files (.jobs.json or any .json) - URLs from the file
            inserted (options are NOT overridden silently; the user's
            current settings are respected, same as if they pasted the
            URLs by hand)

        This is the plumbing that makes "open a .urls file with the
        app" work on Windows once a file association is registered;
        without registration the user can still drag a file onto the
        app's URL box or run `python main.py path/to/file` from a
        terminal.
        """
        from pathlib import Path as _Path

        any_input = False
        torrent_sources: list = []
        for raw in args:
            arg = (raw or "").strip()
            if not arg:
                continue
            if arg.startswith(("http://", "https://")):
                if self._w._url_allowed(arg):
                    self._w._insert_url_line(arg)
                    any_input = True
                else:
                    self._w.log("Skipped a link blocked by your host rules.")
                continue
            mdu_target = _extract_mdu_scheme_url(arg)
            if mdu_target:
                if not self._w._url_allowed(mdu_target):
                    self._w.log("Skipped a link blocked by your host rules.")
                    continue
                self._w._insert_url_line(mdu_target)
                self._w.log(f"Added from mdu:// link: {mdu_target}")
                any_input = True
                continue
            if arg.lower().startswith("magnet:"):
                torrent_sources.append(arg)
                continue
            path = _Path(arg)
            if not path.is_file():
                continue
            name_lower = path.name.lower()
            if name_lower.endswith(".torrent"):
                torrent_sources.append(str(path))
                continue
            if name_lower.endswith((".txt", ".urls", ".list")):
                try:
                    with open(path, "rb") as handle:
                        text = handle.read(_MAX_URL_FILE_BYTES).decode("utf-8-sig", errors="ignore")
                except OSError as e:
                    self._w.log(f"Could not read {path.name}: {e}")
                    continue
                urls = self._w._extract_url_candidates(text)
                accepted = [u for u in urls if self._w._url_allowed(u)]
                for u in accepted:
                    self._w._insert_url_line(u)
                self._w.log(f"Imported {len(accepted)} URL(s) from {path.name}.")
                if accepted:
                    any_input = True
            elif name_lower.endswith((".jobs.json", ".json")):
                from core.downloads.queue_manager import import_job_file

                ok, message, payload = import_job_file(str(path))
                if ok and payload:
                    jobs = [j for j in payload["jobs"] if self._w._url_allowed(j["url"])]
                    for job in jobs:
                        self._w._insert_url_line(job["url"])
                    self._w.log(f"Imported {len(jobs)} URL(s) from {path.name}.")
                    any_input = any_input or bool(jobs)
                else:
                    self._w.log(f"Could not open {path.name}: {message}")
        if torrent_sources:
            # Magnet links and .torrent files go to the Add torrents dialog, where the folder and files are chosen.
            if show_page:
                self._w._show_page("torrents")
            self._w.torrents_page.add_dialog(torrent_sources)
        elif any_input and show_page:
            self._w._show_page("download")
            self._w.url_text.setFocus()

    def _on_second_launch(self, args: list) -> None:
        """Another launch (a clicked magnet link, a .torrent file, the shortcut again) handed its arguments over."""
        if self._w.isMinimized():
            self._w.showNormal()
        self._w.show()
        self._w.raise_()
        self._w.activateWindow()
        real = [a for a in args if a and a != "--raise"]
        if real:
            self._w._handle_cli_args(real)

    def _check_saved_queue_state(self) -> None:
        state = QueueManager.load_saved_state()
        if not state:
            return
        items = state.get("items", {})
        raw_skipped = state.get("skipped_private", 0)
        skipped_private = raw_skipped if isinstance(raw_skipped, int) and raw_skipped >= 0 else 0

        if not items:
            if skipped_private:
                QMessageBox.information(
                    self._w,
                    tr("Resume Previous Session", "MainWindow"),
                    tr(
                        "{count} private download(s) from the previous session "
                        "can't be resumed (private items aren't saved to disk). "
                        "They have been discarded.",
                        "MainWindow",
                    ).format(count=skipped_private),
                )
            QueueManager.clear_saved_state()
            return

        reply = QMessageBox.question(
            self._w,
            tr("Resume Previous Session", "MainWindow"),
            tr(
                "A previous session had {count} download(s) in progress.\n\n"
                "Would you like to restore them to the queue?",
                "MainWindow",
            ).format(count=len(items)),
        )
        if reply == QMessageBox.Yes:
            session_options = self._w._current_session_options()
            restored, skipped = self._w.queue_manager.restore_state(
                state,
                on_item_restored=lambda item_id: self._w.queue_manager.apply_session_options(
                    item_id,
                    session_options,
                ),
            )
            self._w.log(f"Restored {restored} download(s) from previous session.")
            report_lines = self._w.queue_manager.last_restore_report.lines()
            if report_lines or skipped:
                shown = report_lines[:12]
                if len(report_lines) > len(shown):
                    shown.append(f"... and {len(report_lines) - len(shown)} more (see the log).")
                QMessageBox.information(
                    self._w,
                    tr("Resume Previous Session", "MainWindow"),
                    tr("Restored {restored} download(s). Some entries need your attention:", "MainWindow").format(
                        restored=restored
                    )
                    + "\n\n"
                    + "\n".join(shown),
                )
        QueueManager.clear_saved_state()

    def _auto_save(self) -> None:
        try:
            self._w.queue_manager.save_state()
        except Exception as e:  # noqa: BLE001
            logger.error(f"Auto-save error: {e}")

    def _handle_history_action(self, action: str, entry: HistoryEntry) -> None:
        if action in ("process_video", "process_audio"):
            path = entry.get("file_path")
            if path and os.path.isfile(path):
                opener = self._w._open_video_processing if action == "process_video" else self._w._open_audio_processing
                opener([path])
            else:
                self._w._toast(tr("The file is not there any more.", "MainWindow"))
            return
        url = entry.get("url")
        if not url:
            return

        if action == "redownload_current":
            self._w._redownload_from_history([url])
            return

        settings = entry.get("download_settings") or {}
        if action == "use_settings":
            panel_settings = settings.get("panel") or settings
            if not panel_settings:
                QMessageBox.information(
                    self._w,
                    tr("Previous Settings", "MainWindow"),
                    tr("This history entry does not contain saved settings.", "MainWindow"),
                )
            else:
                self._w.options_panel.apply_settings(panel_settings)
                self._w.media_type_combo.setCurrentIndex(
                    self._w.media_type_combo.findData(self._w.options_panel.media_type())
                )
                if settings.get("folder"):
                    self._w.folder_edit.setText(settings["folder"])
                quick_preset = settings.get("quick_preset")
                if quick_preset is not None:
                    self._w.options_panel.quality_preset_combo.setCurrentText(quick_preset)
                self._w._refresh_all_quality_options()
                tab = self._w.video_tabs.get(url)
                if tab and tab.check_result and tab.check_result.get("valid"):
                    self._w._restore_history_tab_settings(tab, settings)
                else:
                    self._w._pending_history_settings[url] = settings
            self._w._redownload_from_history([url])
            return

        if action not in ("clone", "redownload_previous"):
            return
        raw_options = entry.get("download_options")
        if not isinstance(raw_options, dict) or not raw_options:
            QMessageBox.information(
                self._w,
                tr("Clone Previous Download", "MainWindow"),
                tr("This history entry does not contain saved download options.", "MainWindow"),
            )
            return

        options = _clone_safe_options(raw_options)
        clip_range = options.pop("clip_range", None)
        if isinstance(clip_range, dict) and clip_range:
            end_time = clip_range.get("end_time")
            span = {
                "start_time": clip_range.get("start_time", 0.0),
                "end_time": end_time if end_time is not None else float("inf"),
            }
            options["download_ranges"] = lambda info, ydl, _span=span: [dict(_span)]

        folder = Path(entry.get("folder") or settings.get("folder") or self._w.folder_edit.text())
        title = entry.get("title") or url
        video_id = entry.get("video_id")
        outtmpl = options.get("outtmpl")
        if isinstance(outtmpl, dict):
            outtmpl = outtmpl.get("default")
        outtmpl = outtmpl if isinstance(outtmpl, str) else self._w.options_panel.current_outtmpl()
        duplicate_action = self._w._duplicate_action(
            url,
            video_id,
            title,
            folder,
            outtmpl,
            allow_overwrite=action != "clone",
        )
        if duplicate_action == "skip":
            return
        reserved_title = None
        if duplicate_action == "overwrite":
            options["overwrites"] = True
            options["continuedl"] = False
            reserved_title = self._w.queue_manager.reserve_exact_title(folder, title)
        elif action == "clone" or duplicate_action == "anyway":
            if "%(title)s" in outtmpl:
                outtmpl, reserved_title = self._w.queue_manager.reserve_unique_title(
                    folder,
                    outtmpl,
                    title,
                    True,
                )
            else:
                outtmpl, reserved_title = self._w.queue_manager.reserve_unique_output_template(folder, outtmpl)
        else:
            reserved_title = self._w.queue_manager.reserve_exact_title(folder, title)

        # R3: build the full base options dict first, then overlay the
        # history's per-download options on top. Before this, the code
        # set options["outtmpl"] = outtmpl directly (a *relative*
        # template like "%(title)s.%(ext)s") and never called
        # _build_base_options, so:
        #   * yt-dlp wrote the file into the process working directory
        #     instead of the entry's folder - outtmpl was never joined
        #     with `folder`;
        #   * ffmpeg_location / js_runtimes were missing, so merge and
        #     thumbnail-embed steps failed on any machine that relied on
        #     the bundled ffmpeg (which is exactly the configuration
        #     where users tend to hit this path);
        #   * socket_timeout, retries: 0, concurrent_fragment_downloads,
        #     aria2c, speed limit, and the current session's proxy /
        #     cookies / user-agent were all absent.
        #
        # The two-source overlay works because _history_safe_options
        # filters out outtmpl, proxy, cookiefile, cookiesfrombrowser,
        # and user_agent - none of those keys exist in `options`, so
        # base's values (outtmpl = str(folder / outtmpl), the current
        # session's proxy/cookies) survive the update. Everything else
        # in the history (format, postprocessors, merge_output_format,
        # writesubtitles, embedmetadata, sponsorblock_*, and the
        # overwrites/continuedl flags set above for the overwrite
        # branch) lands on top and wins, which is what we want - the
        # history entry is a snapshot of *how* the download was made,
        # and a clone should reproduce that.
        merged_options = self._w._build_base_options(folder, outtmpl)
        merged_options.update(options)

        # M24.1: item["retry_policy"] is written verbatim into
        # queue-state.json and is NOT covered by persistence's
        # _scrub_download_settings filter. Passing the entire panel dict
        # here (as the old code did when settings["panel"] existed)
        # polluted every persisted retry_policy with the panel's
        # media_type / container / preferred_quality / aria2c settings.
        # Pull out only the keys the retry path actually consumes, and
        # fall back to the live policy if the snapshot lacks them.
        snapshot_panel = settings.get("panel") or {}
        filtered_retry_policy = {k: snapshot_panel[k] for k in RETRY_POLICY_KEYS if k in snapshot_panel}
        if not filtered_retry_policy:
            filtered_retry_policy = self._w.options_panel.retry_policy()

        DownloadJob(
            url=url,
            options=merged_options,
            title=title,
            folder=str(folder),
            website=entry.get("website", "Unknown"),
            reserved_folder=str(folder),
            reserved_title=reserved_title,
            video_id=video_id,
            download_settings=settings,
            retry_policy=filtered_retry_policy,
        ).enqueue_with(self._w.queue_manager)
        self._w.statusBar().showMessage(tr("Cloned download added to the queue.", "MainWindow"), 5000)

    def _redownload_from_history(self, urls: list) -> None:
        existing = self._w.url_text.toPlainText()
        current_lines = set(existing.splitlines())
        new_urls = [u for u in urls if u not in current_lines]
        if new_urls:
            joined = "\n".join(new_urls)
            self._w.url_text.setPlainText((existing + "\n" + joined) if existing.strip() else joined)
        self._w._show_page("download")
        self._w.log(f"Re-queued {len(urls)} URL(s) from history.")
        self._w._toast(
            tr("Re-queued {count} URL(s) from history.", "MainWindow").format(count=len(urls)),
            "info",
        )

    def _startup_dependency_check(self) -> None:
        """Phase 6: quietly check for required tools in the background
        and surface a banner if anything is missing, instead of always
        opening a modal dialog. The dialog is still one click away via
        the banner's "Fix it" button."""
        run_in_background(
            run_dependency_checks,
            self._w.folder_edit.text(),
            on_done=self._w._on_startup_dependencies_ready,
            pool=quick_pool,
        )

    def _auto_clean_stale_partials(self) -> None:
        """Move partial files nobody owns, untouched for the chosen number of days, into a _stale folder (or the
        Recycle Bin, when chosen).

        Off unless the person turned it on in Settings → Downloads. Moved, never deleted for good, so it can be undone.
        Runs at start and, when "once a day" is on, again every 24 hours while the app stays open."""
        if not self._w.settings.get("auto_clean_stale_partials", False):
            return
        folder = self._w.folder_edit.text()
        days = int(self._w.settings.get("auto_clean_stale_days", 30))
        manager = self._w.queue_manager
        to_trash = self._w.settings.get("auto_clean_stale_action", "stale") == "trash"

        def sweep() -> int:
            orphans = manager.find_orphaned_partials(folder, days)
            if not orphans:
                return 0
            if to_trash:
                moved, _errors = manager.delete_orphaned_partials(orphans, None, True)
            else:
                moved, _errors = manager.delete_orphaned_partials(orphans, Path(folder) / "_stale")
            return moved

        run_in_background(sweep, on_done=self._w._on_auto_clean_done)

    def _on_auto_clean_done(self, moved) -> None:
        if isinstance(moved, int) and moved > 0:
            to_trash = self._w.settings.get("auto_clean_stale_action", "stale") == "trash"
            where = tr("the Recycle Bin", "MainWindow") if to_trash else tr("the _stale folder", "MainWindow")
            self._w.log(f"Moved {moved} stale partial file(s) to {where}.")
            self._w._toast(
                tr("Moved {count} stale partial file(s) to {where}.", "MainWindow").format(count=moved, where=where),
                "info",
            )

    def _on_startup_dependencies_ready(self, results: list) -> None:
        self._w.log("Startup dependency check: " + summarize_dependency_results(results))
        missing = [r for r in results if r.get("required") and not r.get("ok")]
        if not missing:
            self._w._dismiss_banner("dependencies")
            return
        tools = dependency_install.missing_tools(results)
        if tools and not self._w.settings.get("deps_wizard_done", False):
            self._w.settings["deps_wizard_done"] = True
            QTimer.singleShot(400, self._w._open_dependency_wizard)
        names = ", ".join(r["name"] for r in missing)
        self._w._show_banner(
            "dependencies",
            "warning",
            tr(
                "Some required tools are missing ({names}). Downloads that need "
                "them will fail until they're installed.",
                "MainWindow",
            ).format(names=names),
            tr("Fix it", "MainWindow"),
            self._w._open_dependency_wizard if tools else self._w._manual_dependency_check,
        )
        self._w._toast(
            tr("Missing required tools: {names}", "MainWindow").format(names=names),
            "warning",
        )

    def _open_dependency_wizard(self) -> None:
        """Choose and install FFmpeg, aria2 or Deno; with nothing missing, open the diagnostics instead."""
        from ui.dialogs.dependency_wizard import DependencyWizard

        def show(results: list) -> None:
            tools = dependency_install.missing_tools(results)
            if not tools:
                self._w._toast(tr("All helper tools are installed.", "MainWindow"), "info")
                return
            DependencyWizard(tools, self._w.folder_edit.text(), self._w).exec()
            run_in_background(
                run_dependency_checks,
                self._w.folder_edit.text(),
                on_done=self._w._on_startup_dependencies_ready,
                pool=quick_pool,
            )

        run_in_background(run_dependency_checks, self._w.folder_edit.text(), on_done=show, pool=quick_pool)

    def _manual_dependency_check(self) -> None:
        dlg = DependencyDialog(
            self._w.folder_edit.text(),
            self._w.options_panel.proxy(),
            self._w.options_panel.cookie_ydl_options(),
            self._w,
        )
        dlg.results_ready.connect(
            lambda results: self._w.log("Dependency check: " + summarize_dependency_results(results))
        )
        dlg.exec()

    def _show_stats(self) -> None:
        from ui.system.tools import StatisticsDashboard

        StatisticsDashboard(self._w).exec()

    def _open_supported_sites(self, initial_filter: str = "") -> None:
        """Open the supported-sites dialog. `initial_filter` is used by
        the "unsupported URL" banner's action to land the user on the
        exact hostname that failed, rather than an unfiltered list."""
        from ui.dialogs.dialogs import SupportedSitesDialog

        SupportedSitesDialog(self._w, initial_filter=initial_filter).exec()

    def _apply_window_level_settings(self, s: dict) -> None:
        # Take ownership of the settings dict up front. Before this,
        # the method only *read* from `s` and relied on every caller
        # having assigned `self._w.settings = s` first. Two paths today
        # (`_import_settings`, `_restore_settings_backup`) happen to
        # do that, but a future caller that didn't would leave
        # `self._w.settings` and the widgets pointing at different data
        # — and code that reads from `self._w.settings` (e.g.
        # _check_thumbnail_embed_compatibility) would silently use
        # the pre-apply value. Doing the assignment here makes the
        # contract "the argument *is* the new settings" explicit and
        # drops the implicit precondition.
        self._w.settings = s
        self._w.dark_mode = s.get("dark_mode", False)
        self._w.theme_mode = s.get("theme_mode", "manual")
        self._w.options_panel.apply_settings(s)
        self._w._refresh_download_profile_combo()
        selected_profile_id = s.get("download_profile_id", "")
        if selected_profile_id:
            self._w._apply_download_profile(selected_profile_id)
        self._w.media_type_combo.setCurrentIndex(self._w.media_type_combo.findData(self._w.options_panel.media_type()))
        self._w.folder_edit.setText(s.get("folder", str(Path.home() / "Downloads")))
        self._w.queue_widget.concurrency_spin.setValue(s.get("max_concurrent_downloads", 2))
        if hasattr(self._w.queue_widget, "speed_limit_combo"):
            self._w.queue_widget.speed_limit_combo.setCurrentText(s.get("speed_limit", SPEED_LIMIT_OPTIONS[0]))
        if hasattr(self._w.queue_widget, "custom_speed_edit"):
            self._w.queue_widget.custom_speed_edit.setText(s.get("custom_speed", ""))
        per_domain_cap = int(s.get("max_concurrent_per_domain", 2) or 2)
        self._w.queue_widget.per_domain_spin.setValue(per_domain_cap)
        self._w.queue_manager.set_max_concurrent_per_domain(per_domain_cap)
        # Same pattern as __init__ - see the comment there.
        self._w.queue_widget.load_scheduled_start(s.get("scheduled_start", ""))
        self._w.queue_manager.restore_schedule_target(s.get("scheduled_start_at", ""))

        self._w.queue_widget.notify_on_complete_check.setChecked(s.get("notify_on_complete", True))
        self._w.queue_widget.notify_all_done_check.setChecked(s.get("notify_only_when_all_done", False))
        self._w.clipboard_monitor_check.setChecked(s.get("clipboard_monitor", False))
        self._w.drop_zone_check.setChecked(bool(s.get("drop_zone_visible", False)))
        self._w.api_check.setChecked(bool(s.get("api_enabled", False)))
        self._w.start_for_browser_check.setChecked(bool(s.get("start_app_for_browser", False)))
        self._w.private_mode_check.setChecked(s.get("private_mode", False))
        self._w.watch_folder_edit.setText(s.get("watch_folder_path", ""))
        self._w.watch_folder_check.setChecked(s.get("watch_folder_enabled", False))
        if hasattr(self._w, "pause_on_battery_check"):
            self._w.pause_on_battery_check.blockSignals(True)
            self._w.pause_on_battery_check.setChecked(s.get("pause_on_battery", False))
            self._w.pause_on_battery_check.blockSignals(False)
            self._w._check_battery()
        if hasattr(self._w, "pause_on_metered_check"):
            self._w.pause_on_metered_check.blockSignals(True)
            self._w.pause_on_metered_check.setChecked(s.get("pause_on_metered", False))
            self._w.pause_on_metered_check.blockSignals(False)
            if self._w._qnetinfo is not None:
                self._w.queue_manager.set_metered_hold(
                    s.get("pause_on_metered", False) and self._w._qnetinfo.isMetered()
                )
            else:
                self._w.queue_manager.set_metered_hold(False)
        # Phase 5 item 8: keep the completion combo in sync with the
        # imported/restored settings. Read-only reflection; the user's
        # explicit confirmation flow only fires from manual edits.
        if hasattr(self._w, "completion_action_combo"):
            idx = self._w.completion_action_combo.findData(
                s.get("completion_action", "none"),
            )
            self._w.completion_action_combo.blockSignals(True)
            self._w.completion_action_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._w.completion_action_combo.blockSignals(False)
        # Close-button behavior: sync the combo when settings are
        # imported or restored. The validated dict already carries
        # close_behavior (either explicitly set or migrated from
        # minimize_to_tray), so this is straightforward.
        if hasattr(self._w, "close_behavior_combo"):
            idx = self._w.close_behavior_combo.findData(
                s.get("close_behavior", "tray_always"),
            )
            self._w.close_behavior_combo.blockSignals(True)
            self._w.close_behavior_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._w.close_behavior_combo.blockSignals(False)
        if hasattr(self._w, "completion_delay_spin"):
            self._w.completion_delay_spin.blockSignals(True)
            self._w.completion_delay_spin.setValue(int(s.get("completion_action_delay_seconds", 60) or 60))
            self._w.completion_delay_spin.blockSignals(False)
        # Phase 7 item 11: sync the webhook URL and event checkboxes
        # when settings are imported or restored.
        if hasattr(self._w, "webhook_url_edit"):
            self._w.webhook_url_edit.blockSignals(True)
            self._w.webhook_url_edit.setText(s.get("webhook_url", ""))
            self._w.webhook_url_edit.blockSignals(False)
            # Re-run validation styling.
            self._w._on_webhook_url_changed(s.get("webhook_url", ""))
        if hasattr(self._w, "_webhook_event_checks"):
            wanted = set(s.get("webhook_events") or [])
            for key, check in self._w._webhook_event_checks.items():
                check.blockSignals(True)
                check.setChecked(key in wanted)
                check.blockSignals(False)
        # Restore the follow-system checkbox. Must happen before
        # _apply_theme below so the theme_btn label and the checkbox
        # agree with the theme that's about to be applied - and before
        # _sync_theme_with_system, which the timer branch at the end
        # of this method may call.
        #
        # setChecked fires _on_follow_system_toggled if the value
        # actually changed, which would set self._w.theme_mode again and
        # call _sync_theme_with_system. Both are idempotent - the
        # timer restart and the theme application are cheap and
        # produce the same state the explicit call at the end would.
        self._w.follow_system_check.setChecked(self._w.theme_mode == "system")
        # Phase 5 item 7: sync the folder-name edits when settings are
        # imported or restored.
        if hasattr(self._w, "settings_video_folder_edit"):
            self._w.settings_video_folder_edit.blockSignals(True)
            self._w.settings_video_folder_edit.setText(s.get("video_folder_name", "Videos"))
            self._w.settings_video_folder_edit.blockSignals(False)
        if hasattr(self._w, "settings_audio_folder_edit"):
            self._w.settings_audio_folder_edit.blockSignals(True)
            self._w.settings_audio_folder_edit.setText(s.get("audio_folder_name", "Audio"))
            self._w.settings_audio_folder_edit.blockSignals(False)
        # Items 51, 52: restore the category-folder widgets.
        if hasattr(self._w, "categorize_enabled_check"):
            self._w.categorize_enabled_check.setChecked(
                s.get("categorize_enabled", False),
            )
            from core.base import DEFAULT_CATEGORY_FOLDERS

            for cat_key, edit in self._w._category_folder_edits.items():
                edit.setText(
                    s.get(
                        f"category_folder_{cat_key}",
                        DEFAULT_CATEGORY_FOLDERS.get(cat_key, cat_key.capitalize()),
                    ),
                )
        if hasattr(self._w, "_aux_subfolder_checks"):
            for aux_key, check in self._w._aux_subfolder_checks.items():
                check.setChecked(
                    s.get(f"aux_subfolder_{aux_key}", False),
                )

        # Item 13: sync the font-scale combo when settings are imported
        # or restored from a backup.
        if hasattr(self._w, "font_scale_combo"):
            idx = self._w.font_scale_combo.findData(s.get("ui_font_scale", 100))
            if idx >= 0:
                self._w.font_scale_combo.blockSignals(True)
                self._w.font_scale_combo.setCurrentIndex(idx)
                self._w.font_scale_combo.blockSignals(False)
        if hasattr(self._w, "_auto_update_action"):
            self._w._auto_update_action.setChecked(s.get("auto_check_ytdlp_updates", True))
        if hasattr(self._w, "_auto_app_update_action"):
            self._w._auto_app_update_action.setChecked(s.get("auto_check_app_updates", True))
        if hasattr(self._w, "_app_update_channel_group"):
            wanted = s.get("app_update_channel", "Stable")
            for action in self._w._app_update_channel_group.actions():
                action.setChecked(action.text() == wanted)
            # Phase 5: keep the Settings → General channel dropdown in
            # sync too - it's a second view onto the same setting.
            if hasattr(self._w, "_general_channel_combo"):
                self._w._general_channel_combo.blockSignals(True)
                self._w._general_channel_combo.setCurrentText(wanted)
                self._w._general_channel_combo.blockSignals(False)
        # PART 2: sync the layout-direction combo (imported/restored
        # settings can change it).
        if hasattr(self._w, "layout_direction_combo"):
            idx = self._w.layout_direction_combo.findData(
                s.get("ui_layout_direction", "auto"),
            )
            self._w.layout_direction_combo.blockSignals(True)
            self._w.layout_direction_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._w.layout_direction_combo.blockSignals(False)
        # Imported / restored settings can carry raw yt-dlp options and the
        # Simple/Advanced level; both live outside the widgets above, so
        # without this the old values stayed active until a restart.
        raw_options.set_active(s.get("raw_ydl_options", ""))
        if hasattr(self._w, "post_rules_label"):
            self._w._refresh_rules_summary()
            self._w.post_download_command_edit.setText(s.get("post_download_command", "") or "")
            cloud = getattr(self._w, "cloud_settings", None)
            if cloud is not None:
                cloud.set_from_settings(s)
        if hasattr(self._w, "simple_picker"):
            self._w._apply_ui_level(s.get("ui_level"))
            self._w._sync_simple_picker()
        self._w._apply_theme(self._w.dark_mode)
        if self._w.theme_mode == "system":
            self._w._sync_theme_with_system()
        else:
            self._w._theme_sync_timer.stop()
