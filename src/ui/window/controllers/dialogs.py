"""DialogsMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QMenu,
    QMessageBox,
    QStyle,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
)

from core.base import (
    APP_NAME,
    PLAYLIST_DRY_RUN_THRESHOLD,
    load_ignored_urls,
    logger,
    save_ignored_urls,
    tr,
)
from core.utils import (
    format_size,
    free_disk_bytes,
    normalize_url,
    space_shortfall,
)
from ui.dialogs.dialogs import (
    AdvancedOptionsDialog,
    IgnoredLinksDialog,
    URLPreviewDialog,
    URLRulesDialog,
)
from ui.pages.panels import run_palette
from ui.queue_view.lists import _confirm_plain, _safe_pct
from ui.toolkit import kit as ui_kit
from ui.toolkit.notify_throttle import NotifyThrottle
from ui.window.main_support import _MAX_URL_FILE_BYTES, _find_app_icon_path

try:
    from plyer import notification as plyer_notification

    TOAST_AVAILABLE = True
except ImportError:
    TOAST_AVAILABLE = False


class DialogsController:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def __init__(self, window):
        self._w = window

    def _build_log_box(self) -> QGroupBox:
        box = QGroupBox(tr("Developer console", "MainWindow"))
        v = QVBoxLayout(box)

        toolbar = QHBoxLayout()
        copy_btn = ui_kit.IconPushButton(
            tr("Copy Log", "MainWindow"),
            "copy",
            "text",
        )
        copy_btn.clicked.connect(self._w._copy_log)
        clear_btn = ui_kit.IconPushButton(
            tr("Clear Log", "MainWindow"),
            "trash-2",
            "text",
        )
        clear_btn.clicked.connect(self._w._clear_log)
        toolbar.addWidget(copy_btn)
        toolbar.addWidget(clear_btn)
        toolbar.addStretch(1)
        v.addLayout(toolbar)

        self._w.log_box = QTextEdit()
        self._w.log_box.setObjectName("logBox")
        self._w.log_box.setReadOnly(True)
        self._w.log_box.setFixedHeight(140)
        v.addWidget(self._w.log_box)

        return box

    def _toast(
        self, message: str, level: str = "info", action_text: str = "", on_action=None, duration_ms: int | None = None
    ) -> None:
        """Non-blocking feedback. Safe to call before the toast manager
        exists (falls back to the status bar) so startup paths don't
        need to worry about ordering."""
        if not hasattr(self._w, "_toasts"):
            self._w.statusBar().showMessage(message, 5000)
            return
        self._w._toasts.show(message, level, action_text, on_action, duration_ms)

    def _show_banner(self, banner_id: str, level: str, message: str, action_text: str = "", on_action=None) -> None:
        """Insert (or update) a persistent banner on the Download page.

        Calling with the same id twice updates the existing banner's
        text instead of stacking a second one, so a stream of similar
        failures reads as one row that refreshes."""
        existing = self._w._banners.get(banner_id)
        if existing is not None:
            existing.set_message(message, level)
            # BUG-35: a reused banner must act on the new target, not the
            # one from the first call.
            if on_action is not None:
                old = getattr(existing, "_on_action_cb", None)
                if old is not None:
                    try:
                        existing.action_clicked.disconnect(old)
                    except (RuntimeError, TypeError):
                        pass
                existing.action_clicked.connect(on_action)
                existing._on_action_cb = on_action
            return
        banner = ui_kit.Banner(message, level, action_text)
        if on_action is not None:
            banner.action_clicked.connect(on_action)
            banner._on_action_cb = on_action
        banner.dismissed.connect(lambda bid=banner_id: self._w._remove_banner(bid))
        self._w._banners[banner_id] = banner
        # Prepend so the newest banner sits at the top of the page.
        self._w._banner_host.insertWidget(0, banner)

    def _remove_banner(self, banner_id: str) -> None:
        banner = self._w._banners.pop(banner_id, None)
        if banner is not None:
            self._w._banner_host.removeWidget(banner)
            banner.deleteLater()

    def _dismiss_banner(self, banner_id: str) -> None:
        self._w._remove_banner(banner_id)

    def log(self, message: str) -> None:
        self._w.log_box.append(message)

    def _copy_log(self) -> None:
        text = self._w.log_box.toPlainText().strip()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self._w.log("Log copied to clipboard.")

    def _clear_log(self) -> None:
        self._w.log_box.clear()

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self._w, "Choose download folder", self._w.folder_edit.text())
        if chosen:
            self._w.folder_edit.setText(chosen)

    def _clear_urls(self) -> None:
        previous = self._w.url_text.toPlainText()
        self._w.url_text.clear()
        if previous.strip():
            count = len([line for line in previous.splitlines() if line.strip()])
            self._w._toast(
                tr("Cleared {n} link(s).", "MainWindow").format(n=count),
                action_text=tr("Undo", "MainWindow"),
                on_action=lambda text=previous: self._w._restore_url_text(text),
            )

    def _restore_url_text(self, text: str) -> None:
        # Only restore into an empty box; if the user already typed
        # something new, put the old links after it instead of losing either.
        current = self._w.url_text.toPlainText()
        self._w.url_text.setPlainText(text if not current.strip() else current.rstrip("\n") + "\n" + text)

    def _offer_history_undo(self, removed: list) -> None:
        self._w._toast(
            tr("History cleared ({n} entries).", "MainWindow").format(n=len(removed)),
            action_text=tr("Undo", "MainWindow"),
            on_action=lambda entries=removed: self._w.history_widget.restore_history(entries),
            duration_ms=10000,
        )

    def _clean_url_list(self) -> None:
        from core.utils import checksums_from_text, clean_url_list

        text = self._w.url_text.toPlainText()
        result = clean_url_list(text, self._w._url_rules)
        hashes = {normalize_url(u): h for u, h in checksums_from_text(text).items()}
        self._w.url_text.setPlainText(
            "\n".join(f"{u} {hashes[normalize_url(u)]}" if normalize_url(u) in hashes else u for u in result["kept"])
        )
        self._w.log(
            f"Cleaned URL list: kept {len(result['kept'])}, "
            f"removed {result['removed']} duplicate/invalid/rule-blocked entries."
        )
        if result["blocked"]:
            self._w._url_status_label.setText(
                tr("{count} URL(s) removed by host rules or validation.", "MainWindow").format(count=result["blocked"])
            )

    def _url_allowed(self, url: str) -> bool:
        from core.utils import url_allowed

        return url_allowed(url, self._w._url_rules)

    def _preview_urls(self) -> None:
        urls = self._w._extract_url_candidates(self._w.url_text.toPlainText())
        if not urls:
            QMessageBox.information(
                self._w, tr("URL Preview", "MainWindow"), tr("No URLs were found in the input.", "MainWindow")
            )
            return
        dialog = URLPreviewDialog(urls, self._w, proxy=self._w.options_panel.proxy())
        if dialog.exec():
            from core.utils import checksums_from_text

            hashes = {normalize_url(u): h for u, h in checksums_from_text(self._w.url_text.toPlainText()).items()}
            accepted = [url for url in dialog.selected_urls() if self._w._url_allowed(url)]
            self._w.url_text.setPlainText(
                "\n".join(f"{u} {hashes[normalize_url(u)]}" if normalize_url(u) in hashes else u for u in accepted)
            )

    def _manage_url_rules(self) -> None:
        dialog = URLRulesDialog(self._w)
        dialog.rules_changed.connect(self._w._on_url_rules_changed)
        dialog.exec()

    def _open_search_sites_dialog(self) -> None:
        """Phase 5 item 11: open the site-search dialog and insert the
        resulting ytsearchN: pseudo-URL into the URL box."""
        from ui.dialogs.dialogs import SearchSitesDialog

        dlg = SearchSitesDialog(self._w)
        if dlg.exec() == QDialog.Accepted:
            url = dlg.result_url()
            if url:
                self._w._insert_url_line(url)
                self._w.log(f"Added search: {url}")

    def _on_url_rules_changed(self, rules: dict) -> None:
        self._w._url_rules = rules
        self._w._schedule_scan()

    def _insert_url_line(self, url: str) -> None:
        current = self._w.url_text.toPlainText()
        if url in current.splitlines():
            return
        if current.strip():
            self._w.url_text.appendPlainText(url)
        else:
            self._w.url_text.setPlainText(url)

    def _show_url_context_menu(self, pos) -> None:
        cursor = self._w.url_text.cursorForPosition(pos)
        cursor.select(cursor.SelectionType.LineUnderCursor)
        line = cursor.selectedText().strip()

        menu = QMenu(self._w)
        menu.addAction(tr("Cut", "MainWindow"), self._w.url_text.cut)
        menu.addAction(tr("Copy", "MainWindow"), self._w.url_text.copy)
        menu.addAction(tr("Paste", "MainWindow"), self._w.url_text.paste)
        menu.addSeparator()
        ignore_action = None
        if line:
            shown = line if len(line) <= 50 else line[:47] + "..."
            ignore_action = menu.addAction(tr('Don\u2019t auto-add "{line}" again', "MainWindow").format(line=shown))
        menu.addAction(tr("Manage Ignored Links...", "MainWindow"), self._w._manage_ignored_links)

        chosen = menu.exec(self._w.url_text.viewport().mapToGlobal(pos))
        if ignore_action is not None and chosen is ignore_action:
            self._w._add_to_ignore_list(line)

    def _add_to_ignore_list(self, url: str) -> None:
        normalized = normalize_url(url)
        self._w._ignored_urls.add(normalized)
        save_ignored_urls(list(self._w._ignored_urls))
        remaining = [ln for ln in self._w.url_text.toPlainText().splitlines() if ln.strip() != url.strip()]
        self._w.url_text.setPlainText("\n".join(remaining))
        self._w.log(f"Won't auto-add {normalized} again (clipboard/watch folder).")

    def _manage_ignored_links(self) -> None:
        dlg = IgnoredLinksDialog(parent=self._w)
        dlg.ignored_changed.connect(lambda: setattr(self._w, "_ignored_urls", set(load_ignored_urls())))
        dlg.exec()
        self._w._ignored_urls = set(load_ignored_urls())

    def _import_urls(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self._w, tr("Import URLs", "MainWindow"), "", tr("Text files (*.txt);;All files (*)", "MainWindow")
        )
        if not path:
            return
        try:
            with open(path, "rb") as handle:
                text = handle.read(_MAX_URL_FILE_BYTES).decode("utf-8-sig", errors="ignore")
        except OSError as e:
            self._w.log(f"Import failed: {e}")
            return
        urls = self._w._extract_url_candidates(text)
        accepted = [url for url in urls if self._w._url_allowed(url)]
        for url in accepted:
            self._w._insert_url_line(url)
        self._w.log(f"Imported {len(accepted)} URL(s) from {path}; filtered {len(urls) - len(accepted)} by host rules.")

    def _open_advanced_options(self, initial_category: str = "") -> None:
        dialog = AdvancedOptionsDialog(
            self._w.options_panel.current_settings_dict(),
            self._w.options_panel.quality_preset_combo.currentText(),
            initial_category,
            self._w,
        )
        dialog.tools_requested.connect(
            lambda: (self._w._show_page("settings"), self._w._show_settings_category("Developer"))
        )
        before_preset = self._w.options_panel.quality_preset_combo.currentText()
        if not dialog.exec():
            return

        self._w.options_panel.apply_settings(dialog.options_panel.current_settings_dict())
        preset = dialog.options_panel.quality_preset_combo.currentText()
        # Only touch the profile box when the quick preset actually changed;
        # otherwise pressing OK deselected a saved/built-in profile and cleared
        # every link's chosen format.
        if preset != before_preset:
            self._w.download_preset_combo.setCurrentIndex(max(0, self._w.download_preset_combo.findData(preset)))
        self._w.media_type_combo.setCurrentIndex(self._w.media_type_combo.findData(self._w.options_panel.media_type()))
        self._w._refresh_all_quality_options()

    def _open_command_palette(self) -> None:
        run_palette(self._w, self._w._build_commands(), self._w._recent_commands, self._search_commands)

    def _search_commands(self, query: str) -> list:
        """Matches in the queue and History, shown under the commands in the palette."""
        from core.history.command_search import Command
        from core.history.global_search import search

        w = self._w
        history = getattr(getattr(w, "history_widget", None), "history", [])
        commands = []
        for hit in search(query, w.manager.queue_items, history):
            title, queue = hit["title"], hit["source"] == "queue"

            def go(title=title, queue=queue):
                if queue:
                    w._show_page("queue")
                    w.queue_widget.filter_edit.setText(title)
                else:
                    w._show_page("history")
                    w.history_widget.search_edit.setText(title)

            commands.append(
                Command(
                    f"result.{hit['source']}.{hit['id']}",
                    title,
                    tr("Downloads", "MainWindow") if queue else tr("History", "MainWindow"),
                    icon="list-checks" if queue else "history",
                    run=go,
                )
            )
        return commands

    def _confirm_enough_space(self, base_folder: Path) -> bool:
        """Warn before queueing a batch that likely won't fit. The large-
        playlist confirmation already covers this when it is shown, so this
        only speaks up for smaller batches."""
        if getattr(self._w, "_dry_run_dialog_shown", False):
            return True
        total, _complete = self._w._estimate_batch_bytes()
        free = free_disk_bytes(str(base_folder))
        shortfall = space_shortfall(total, free)
        if shortfall is None:
            return True
        return _confirm_plain(
            self._w,
            tr("Not enough free space", "MainWindow"),
            tr(
                "This batch needs about {need}, but only {free} is free in\n{folder}.\n"
                "You're about {short} short, so some downloads will probably fail.\n\n"
                "Queue it anyway?",
                "MainWindow",
            ).format(need=format_size(total), free=format_size(free), folder=base_folder, short=format_size(shortfall)),
        )

    def _confirm_playlist_dry_run(self, base_folder: Path) -> bool:
        self._w._dry_run_dialog_shown = False
        specs = self._w._playlist_dry_run_specs()

        total_items = sum(s["count"] for s in specs)
        if total_items <= PLAYLIST_DRY_RUN_THRESHOLD:
            return True
        self._w._dry_run_dialog_shown = True

        known_estimates = [s["estimate"] for s in specs if s["estimate"]]
        total_bytes = sum(known_estimates) if known_estimates else None
        size_is_partial = total_bytes is not None and len(known_estimates) < len(specs)

        lines = [
            f"  \u2022 {s['title']}: {s['count']} item(s)"
            + (f", ~{format_size(s['estimate'])}" if s["estimate"] else "")
            for s in specs
        ]
        message = f"About to queue {total_items} playlist items:\n\n" + "\n".join(lines)
        if total_bytes:
            message += f"\n\nEstimated total size: ~{format_size(total_bytes)}"
            if size_is_partial:
                message += " (some videos couldn't be estimated, so the real total may be higher)"

        free = free_disk_bytes(str(base_folder))
        if free is not None:
            message += f"\nFree disk space: {format_size(free)}"
            if total_bytes and total_bytes > free:
                message += "\n\n\u26a0 This may not fit in the available free space."

        message += "\n\nContinue?"

        return _confirm_plain(
            self._w,
            tr("Confirm large playlist download", "MainWindow"),
            message,
        )

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._w._tray_icon = QSystemTrayIcon(self._w)
        # Base icon for the tray. Prefer the app icon; fall back to the
        # stock media-play glyph if assets/ICON.ico is missing so a run
        # without an icon still shows something recognisable. The
        # per-refresh badge/progress overlay in _do_refresh_tray_state
        # draws on top of this same QIcon.
        _tray_icon_path = _find_app_icon_path()
        if _tray_icon_path is not None:
            self._w._tray_base_icon = QIcon(str(_tray_icon_path))
        else:
            self._w._tray_base_icon = self._w.style().standardIcon(QStyle.SP_MediaPlay)
        self._w._tray_icon.setIcon(self._w._tray_base_icon)
        self._w._tray_icon.setToolTip(APP_NAME)
        menu = QMenu(self._w)
        restore_action = menu.addAction(tr("Restore Window", "MainWindow"))
        restore_action.triggered.connect(self._w._restore_from_tray)
        self._w._tray_status_action = menu.addAction(tr("No downloads", "MainWindow"))
        self._w._tray_status_action.setEnabled(False)
        drop_zone_action = menu.addAction(tr("Show / Hide Drop Zone", "MainWindow"))
        drop_zone_action.triggered.connect(self._w._toggle_drop_zone)
        menu.addSeparator()
        self._w._tray_pause_action = menu.addAction(tr("Pause All", "MainWindow"))
        self._w._tray_pause_action.triggered.connect(self._w.queue_manager.pause_all)
        self._w._tray_resume_action = menu.addAction(tr("Resume All", "MainWindow"))
        self._w._tray_resume_action.triggered.connect(self._w.queue_manager.resume_all)
        menu.addSeparator()
        exit_action = menu.addAction(tr("Exit", "MainWindow"))
        exit_action.triggered.connect(self._w._exit_from_tray)
        self._w._tray_icon.setContextMenu(menu)
        self._w._tray_icon.activated.connect(self._w._on_tray_activated)
        self._w._tray_icon.show()
        QApplication.instance().setQuitOnLastWindowClosed(False)
        self._w.queue_manager.summary_changed.connect(self._w._refresh_tray_state)
        self._w.queue_manager.item_changed.connect(lambda _item_id: self._w._refresh_tray_state())
        self._w.queue_manager.item_added.connect(lambda _item_id: self._w._refresh_tray_state())
        self._w._do_refresh_tray_state()

    def _refresh_tray_state(self, *_args) -> None:
        """L18: debounce entry point. Restarting the single-shot timer
        on every item signal collapses a burst into one rebuild."""
        if self._w._tray_icon is None:
            return
        self._w._tray_refresh_timer.start(200)

    def _do_refresh_tray_state(self) -> None:
        """The actual rebuild. Called from the coalesce timer, and
        directly from _setup_tray for the initial render."""
        if self._w._tray_icon is None:
            return
        items = list(self._w.queue_manager.queue_items.values())
        active_items = [item for item in items if item["status"] == "Downloading"]
        queued = sum(item["status"] == "Queued" for item in items)
        paused = sum(item["status"] == "Paused" for item in items)
        verifying = sum(item["status"] == "Verifying" for item in items)
        # Verifying counts as active (the queue manager does too); only the
        # progress average is limited to items that are actually downloading.
        torrents = self._w._torrent_activity()
        queue_active, queue_paused_items = (
            len(active_items) + verifying,
            paused,
        )  # what Pause / Resume in the tray act on
        active = queue_active + torrents["active"]
        queued += torrents["queued"]
        paused += torrents["paused"]
        tracked = active + queued + paused
        progress = (
            int(sum(_safe_pct(item.get("percentage", 0)) for item in active_items) / len(active_items))
            if active_items
            else 0
        )
        status = tr("{active} active, {queued} queued, {paused} paused", "MainWindow").format(
            active=active,
            queued=queued,
            paused=paused,
        )
        # #27: glyph prefix. Same reasoning as the status bar - the
        # tray menu's status line should be readable at a glance when
        # the user's only view of the app is the tray icon.
        if self._w.queue_manager.queue_paused:
            status = tr("\u23f8 {status} \u2022 queue held", "MainWindow").format(status=status)
        elif self._w.queue_manager.metered_hold:
            status = tr("\u23f3 {status} \u2022 metered", "MainWindow").format(status=status)
        elif self._w.queue_manager.battery_hold:
            status = tr("\U0001f50b {status} \u2022 on battery", "MainWindow").format(status=status)
        tooltip = f"{APP_NAME}\n{status}"
        if active_items:
            tooltip += f"\nProgress: {progress}%"
        elif verifying:
            # Finished downloading, now being checked: there is no percentage to show.
            tooltip += "\n" + tr("Checking {n} finished file(s)", "MainWindow").format(n=verifying)
        self._w._tray_icon.setToolTip(tooltip[:127])
        self._w._tray_status_action.setText(status)
        self._w._tray_pause_action.setEnabled(queue_active > 0)
        # Enable Resume when there are Paused items *or* when the queue
        # itself is held. The old check ("paused > 0") left the tray's
        # only way to release a held-but-empty queue greyed out - a
        # user who clicked Pause All when nothing was downloading had
        # no tray-side way back, and might not even realise the tray
        # was the wrong place to look.
        self._w._tray_resume_action.setEnabled(
            queue_paused_items > 0
            or self._w.queue_manager.queue_paused
            or self._w.queue_manager.metered_hold
            or self._w.queue_manager.battery_hold
        )

        # Item 42-44 patch: use the base icon stored in _setup_tray
        # (the app icon, or the stock glyph if the app icon is
        # missing). QIcon.pixmap() scales a multi-resolution .ico down
        # to 64x64 cleanly; a single-resolution .ico also works - Qt
        # smooth-scales it. Null-guard is still needed for the
        # theoretical case of a corrupt / empty icon file.
        pixmap = self._w._tray_base_icon.pixmap(64, 64)
        if pixmap.isNull():
            pixmap = QPixmap(64, 64)
            pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#202124"))
        badge = QRect(38, 0, 26, 22)
        painter.drawRoundedRect(badge, 10, 10)
        painter.setPen(QColor("white"))
        painter.setFont(QFont("Segoe UI", 9, QFont.Bold))
        painter.drawText(badge, Qt.AlignCenter, str(min(tracked, 99)))
        track = QRect(2, 58, 60, 5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#737373"))
        painter.drawRoundedRect(track, 2, 2)
        if active:
            painter.setBrush(QColor("#2E8B57"))
            painter.drawRoundedRect(QRect(2, 58, max(3, int(60 * progress / 100)), 5), 2, 2)
        painter.end()
        self._w._tray_icon.setIcon(QIcon(pixmap))

    def _restore_from_tray(self) -> None:
        self._w.showNormal()
        self._w.raise_()
        self._w.activateWindow()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._w._restore_from_tray()

    def _exit_application(self) -> None:
        """File → Exit / Ctrl+Q / tray Exit.

        Sets _force_exit so closeEvent doesn't divert to
        hide-to-tray, then quits only if the window actually closes.
        Before this, File → Exit and Ctrl+Q called self._w.close()
        directly; with minimize_to_tray on, closeEvent saw the tray
        icon and a clean close-event and hid the window instead - so
        the menu action and Ctrl+Q both looked identical to the X
        button and the app never quit.

        The reset on cancel handles the other half of the bug: if the
        user answered No to the "downloads still running" prompt,
        close() returns False and _force_exit was left True. The next
        X-button click would then skip minimize-to-tray and re-ask the
        same question - surprising, since that click was supposed to
        hide the window. Resetting here restores the normal behavior
        for the next click."""
        self._w._force_exit = True
        if self._w.close():
            QApplication.quit()
        else:
            self._w._force_exit = False

    def _exit_from_tray(self) -> None:
        """Tray menu's Exit. Delegates to _exit_application so the two
        entry points share the same contract - setting _force_exit,
        closing, quitting on success, and clearing the flag on
        cancel."""
        self._w._exit_application()

    def _on_item_finished(self, item_id: str) -> None:
        """Finished-download toast: Open file and Show in folder; several finishes in a row become one message.

        Only used while the window is visible; a hidden window gets the tray message from _show_notification."""
        import time

        from core.utils import open_file, reveal_file

        if not (self._w.isVisible() and not self._w.isMinimized() and hasattr(self._w, "_toasts")):
            return
        item = self._w.queue_manager.get_item(item_id) or {}
        path = item.get("file_path") or ""
        group = getattr(self._w, "_finish_group", None)
        now = time.monotonic()
        if group and now - group["at"] < self._w.FINISH_GROUP_SECONDS:
            group["count"] += 1
            group["at"] = now
            group["path"] = path or group["path"]
            if group["toast"] is not None:
                self._w._toasts.dismiss(group["toast"], animate=False)
        else:
            group = self._w._finish_group = {
                "count": 1,
                "at": now,
                "path": path,
                "toast": None,
                "title": str(item.get("title") or "")[:50],
            }
        if group["count"] == 1:
            text = tr("Download Complete: {title}", "MainWindow").format(title=group["title"])
        else:
            text = tr("{count} downloads finished", "MainWindow").format(count=group["count"])
        target = group["path"]
        if group["count"] == 1 and target:
            group["toast"] = self._w._toasts.show(
                text,
                "success",
                tr("Show in folder", "MainWindow"),
                lambda p=target: reveal_file(p),
                extra_text=tr("Open file", "MainWindow"),
                on_extra=lambda p=target: open_file(p),
            )
        else:
            group["toast"] = self._w._toasts.show(
                text, "success", tr("Show in Queue", "MainWindow"), lambda: self._w._show_page("queue")
            )

    def _show_notification(self, title: str, message: str, success: bool) -> None:
        """Phase 6: prefer an in-window toast when the user can see it,
        and only fall back to a tray balloon when the window is hidden
        or minimized - a balloon for something already on screen is
        just noise. The status bar remains the last-resort fallback."""
        # Item 44: the low-disk warning is also delivered via
        # queue_manager.storage_warning, which main.py turns into an
        # actionable toast (with a "Clean up..." button) AND a
        # persistent banner. Skip the generic version here so the user
        # sees one consistent message, not two toasts for one event.
        if title == tr("Storage Warning", "QueueManager"):
            return
        window_visible = self._w.isVisible() and not self._w.isMinimized()
        level = "success" if success else "error"

        if window_visible and hasattr(self._w, "_toasts") and title == tr("Download Complete", "QueueManager"):
            return  # _on_item_finished shows this one, with its buttons and grouping

        if window_visible and hasattr(self._w, "_toasts"):
            self._w._toasts.show(f"{title}: {message}", level)
            return

        if self._w._tray_icon is not None and self._w._tray_icon.supportsMessages():
            throttle = self.__dict__.setdefault("_balloon_throttle", NotifyThrottle())
            if not throttle.allow():
                return  # a burst of finished files: the queue and History already list them
            icon = QSystemTrayIcon.Information if success else QSystemTrayIcon.Warning
            self._w._tray_icon.showMessage(title, message, icon, 6000)
            return
        try:
            if TOAST_AVAILABLE:
                plyer_notification.notify(title=title, message=message, timeout=5)
                return
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Notification error: {e}")
        self._w.statusBar().showMessage(f"{title}: {message}", 5000)
