"""LinksMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

import datetime
import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    check_subscription,
    is_due,
    logger,
    merge_user_edits,
    save_subscriptions,
    tr,
)
from core.system import suppressed
from ui.queue_view.lists import _confirm_plain
from ui.system.tools import run_in_background
from ui.toolkit import kit as icons
from ui.toolkit import kit as ui_kit
from ui.window.main_support import _muted
from ui.window.settings_nav import SettingsCategories


class ToolCard(QGroupBox):
    """A whole-card button: click, Enter or Space opens the tool; Tab reaches it and shows a focus ring."""

    CARD_WIDTH = 270
    CARD_HEIGHT = 120

    def __init__(self, on_click, parent=None):
        super().__init__(parent)
        self._on_click = on_click
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    def activate(self) -> None:
        self._on_click()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.activate()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.activate()
        else:
            super().keyPressEvent(event)


class LinksController:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def __init__(self, window):
        self._w = window

    def _build_tools_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        page = QWidget()
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(16)

        layout.addWidget(
            _muted(
                tr(
                    "Utilities for diagnosing problems and managing authentication - not "
                    "things you need for a normal download.",
                    "MainWindow",
                )
            )
        )

        # Phase 5: grouped into three sections so a first-time user can
        # see at a glance what belongs to what, instead of eight equal
        # cards in two ambiguous rows.
        layout.addWidget(
            self._w._build_tool_section(
                tr("Diagnostics", "MainWindow"),
                [
                    (
                        "stethoscope",
                        tr("Diagnostics Center", "MainWindow"),
                        tr("Test network access, proxy, cookies, and download dependencies.", "MainWindow"),
                        self._w._manual_dependency_check,
                    ),
                    (
                        "chart-column",
                        tr("Statistics", "MainWindow"),
                        tr("Download counts, totals, and recent activity.", "MainWindow"),
                        self._w._show_stats,
                    ),
                    (
                        "globe",
                        tr("Supported Sites", "MainWindow"),
                        tr(
                            "Browse every site yt-dlp can download from, searchable by name, hostname, or description.",
                            "MainWindow",
                        ),
                        self._w._open_supported_sites,
                    ),
                ],
            )
        )

        auth_items = [
            (
                "cookie",
                tr("Cookie Profiles", "MainWindow"),
                tr("Manage saved cookie profiles for sites that need a login.", "MainWindow"),
                self._w._open_cookie_profiles_dialog,
            ),
        ]
        from ui.dialogs.dialogs import webengine_available

        if webengine_available():
            auth_items.append(
                (
                    "key-round",
                    tr("Log In & Save Cookies", "MainWindow"),
                    tr("Log into a site inside the app and save the session as a cookie profile.", "MainWindow"),
                    self._w._open_login_browser,
                ),
            )
        layout.addWidget(self._w._build_tool_section(tr("Authentication", "MainWindow"), auth_items))

        layout.addWidget(
            self._w._build_tool_section(
                tr("Media", "MainWindow"),
                [
                    (
                        "scan-search",
                        tr("Media Inspector", "MainWindow"),
                        tr(
                            "Explore media streams, metadata, chapters, color details, and export a report.",
                            "MainWindow",
                        ),
                        self._w._open_media_inspector,
                    ),
                    (
                        "tags",
                        tr("Metadata Editor", "MainWindow"),
                        tr(
                            "Edit and preview tags, batch-edit safe copies, and reuse metadata templates.", "MainWindow"
                        ),
                        self._w._open_metadata_editor,
                    ),
                    (
                        "file-json",
                        tr("FFprobe", "MainWindow"),
                        tr("View complete technical probe output as JSON.", "MainWindow"),
                        self._w._open_ffprobe,
                    ),
                    (
                        "files",
                        tr("Duplicate File Finder", "MainWindow"),
                        tr(
                            "Find repeated filenames and byte-identical files by SHA-256; nothing is deleted.",
                            "MainWindow",
                        ),
                        self._w._open_duplicate_file_finder,
                    ),
                    # Item 12: orphaned-partial sweep.
                    (
                        "trash-2",
                        tr("Clean Up Partial Files", "MainWindow"),
                        tr(
                            "Find and delete .part/.ytdl/.aria2 files not owned by any current queue item.",
                            "MainWindow",
                        ),
                        self._w._cleanup_orphaned_partials,
                    ),
                    # P1 (items 23-30): audio post-processing.
                    (
                        "sliders-horizontal",
                        tr("Audio Processing", "MainWindow"),
                        tr(
                            "Apply channel, sample-rate, volume, fades, silence "
                            "trim, loudness normalisation, and ReplayGain tags "
                            "to audio files.",
                            "MainWindow",
                        ),
                        self._w._open_audio_processing,
                    ),
                    # P2 (items 32-41): video post-processing.
                    (
                        "film",
                        tr("Video Processing", "MainWindow"),
                        tr(
                            "Resize, re-encode, crop, rotate, deinterlace, "
                            "tone-map HDR, split by time/size, or interpolate "
                            "frame rate on video files.",
                            "MainWindow",
                        ),
                        self._w._open_video_processing,
                    ),
                ],
            )
        )

        layout.addStretch(1)
        self._w._refresh_tool_card_icons()
        return scroll

    def _build_tool_section(self, title: str, items: list) -> QWidget:
        """A titled section containing one or more tool cards.

        Phase 5: cards used to be laid out as one flat grid with no
        grouping - reading order was inferred, and Diagnostics /
        Authentication / Media were mixed together. A section header
        makes the grouping explicit and is what the plan calls for."""
        section = QFrame()
        section.setProperty("toolSection", True)
        section.setFrameShape(QFrame.NoFrame)
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 0, 0, 0)
        section_layout.setSpacing(10)

        header = QLabel(title)
        header.setProperty("role", "title")
        section_layout.addWidget(header)

        cards_row = ui_kit.FlowLayout(
            h_spacing=12, v_spacing=12
        )  # wraps, so a long row never forces a horizontal scrollbar
        for icon_name, translated_title, translated_description, callback in items:
            cards_row.addWidget(
                self._w._build_tool_card(
                    icon_name,
                    translated_title,
                    translated_description,
                    callback,
                )
            )
        section_layout.addLayout(cards_row)
        return section

    def _build_tool_card(self, icon_name: str, title: str, description: str, on_click) -> QGroupBox:
        box = ToolCard(on_click)
        box.setObjectName("toolCard")  # no title, so no title gap above the content
        box.setAccessibleName(title)
        box.setAccessibleDescription(description)
        box.setToolTip(description)
        v = QVBoxLayout(box)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        icon_label = QLabel()
        icon_label.setFixedSize(24, 24)
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setPixmap(icons.pixmap(icon_name, ui_kit.palette()["accent"], 22, 2))
        icon_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        header.addWidget(icon_label, 0, Qt.AlignVCenter)
        title_label = QLabel(title)
        title_label.setProperty("role", "title")
        title_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        header.addWidget(title_label, 1)
        v.addLayout(header)

        desc = _muted(description)
        desc.setAttribute(Qt.WA_TransparentForMouseEvents)
        v.addWidget(desc)
        v.addStretch(1)

        self._w._tool_card_icons.append((icon_label, icon_name))
        return box

    def _open_cookie_profiles_dialog(self) -> None:
        from ui.dialogs.dialogs import CookieProfilesDialog

        CookieProfilesDialog(parent=self._w).exec()

    def _open_url_in_browser(self, url: str) -> None:
        """Open `url` in the OS default browser.

        Used by the DRM banner's action: yt-dlp can't decrypt DRM-
        protected content, but a browser can at least render the page
        so the user can search for an alternative source or verify
        what's actually on offer. Best-effort - any exception from
        `webbrowser.open` (no default handler configured, sandboxed
        environment, etc.) is swallowed so the user isn't blocked by
        a secondary failure while trying to work around the first.
        """
        import webbrowser

        if not str(url or "").lower().startswith(("http://", "https://")):
            return  # never hand file:, javascript: or custom schemes to the system
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            suppressed.note()

    def _on_card_fix(self, url: str, action_id: str) -> None:
        """One-click fix chosen on a link card whose check failed."""
        if action_id == "open_url":
            self._w._open_url_in_browser(url)
        elif action_id == "as_file":
            self._w._add_link_as_file(url)
        else:
            self._w._on_fix_action(action_id, "")

    def _add_link_as_file(self, url: str) -> None:
        """Queue a link yt-dlp could not check as a plain file download."""
        from core.downloads.queue_manager import build_direct_job

        folder = self._w._effective_base_folder(False)
        job = build_direct_job(self._w.options_panel, folder, self._w.options_panel.retry_policy(), url, "Direct")
        self._w._tag_package(job)
        job.enqueue_with(self._w.queue_manager)
        self._w._toast(tr("Added as a file download.", "MainWindow"))

    def _on_fix_action(self, action_id: str, item_id: str) -> None:
        """One-click fix chosen on a failed queue item."""
        item = self._w.queue_manager.get_item(item_id) or {}
        if action_id == "login":
            from ui.dialogs.dialogs import webengine_available

            if webengine_available():
                self._w._open_login_browser()
            else:
                self._w._open_cookie_profiles_dialog()
        elif action_id == "update_ytdlp":
            self._w._check_ytdlp_update(silent=False)
        elif action_id == "diagnostics":
            self._w._manual_dependency_check()
        elif action_id == "open_folder":
            from core.utils import open_folder

            target = item.get("folder") or self._w.folder_edit.text()
            if target and os.path.isdir(target):
                open_folder(target)
            else:
                self._w._open_save_folder()
        elif action_id == "open_url" and item.get("url"):
            self._w._open_url_in_browser(item["url"])
        elif action_id == "as_file" and item.get("url"):
            self._w._retry_as_file(item_id)

    def _retry_as_file(self, item_id: str) -> str | None:
        """Run a failed link again through the plain-file engine (for a link yt-dlp does not understand that is
        really a file). The item keeps its place and settings; only the engine changes."""
        from core.downloads.queue_manager import build_direct_job

        item = self._w.queue_manager.get_item(item_id)
        if not item or not item.get("url"):
            return None
        folder = self._w._effective_base_folder(bool(item.get("private")))
        job = build_direct_job(
            self._w.options_panel,
            folder,
            self._w.options_panel.retry_policy(),
            item["url"],
            item.get("website") or "Direct",
        )
        return self._w.queue_manager.retry_item(item_id, option_overrides=dict(job.options))

    def _open_login_browser(self) -> None:
        from ui.dialogs.dialogs import LoginBrowserDialog

        LoginBrowserDialog(parent=self._w).exec()

    def _open_media_inspector(self) -> None:
        from ui.system.tools import MediaInspectorDialog

        MediaInspectorDialog(parent=self._w).exec()

    def _open_metadata_editor(self) -> None:
        from ui.system.tools import MetadataEditorDialog

        MetadataEditorDialog(parent=self._w).exec()

    def _open_ffprobe(self) -> None:
        from ui.system.tools import FFprobeDialog

        FFprobeDialog(parent=self._w).exec()

    def _open_duplicate_file_finder(self) -> None:
        from ui.system.tools import DuplicateFilesDialog

        DuplicateFilesDialog(parent=self._w).exec()

    def _show_tool_dialog(self, dialog, files=None) -> None:
        """Show a processing dialog next to the main window (not modal), so the queue and the pages stay usable while
        it is open. It is kept alive here and dropped when it closes."""
        from PySide6.QtCore import Qt

        if files:
            dialog.add_paths(files)
        dialog.setModal(False)
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        open_dialogs = self._w.__dict__.setdefault("_open_tool_dialogs", [])
        open_dialogs.append(dialog)
        dialog.destroyed.connect(lambda *_: open_dialogs.remove(dialog) if dialog in open_dialogs else None)
        dialog.show()
        dialog.raise_()

    def _open_audio_processing(self, files=None) -> None:
        """P1 (items 23-30): open the audio-processing dialog."""
        from ui.system.tools import AudioProcessingDialog

        self._w._show_tool_dialog(
            AudioProcessingDialog(parent=self._w, default_folder=self._w.folder_edit.text()), files
        )

    def _open_video_processing(self, files=None) -> None:
        """P2 (items 32-41): open the video-processing dialog."""
        from ui.system.tools import VideoProcessingDialog

        self._w._show_tool_dialog(
            VideoProcessingDialog(parent=self._w, default_folder=self._w.folder_edit.text()), files
        )

    def _export_diagnostic_bundle(self) -> None:
        """PART 2: package logs + redacted settings + versions for a bug
        report. The user sees exactly what will be included before the
        file is written.
        """
        from core.downloads.services import create_bundle, describe_bundle_contents

        preview = describe_bundle_contents(
            self._w._current_settings_dict(),
            self._w.queue_manager.queue_items,
        )
        if not _confirm_plain(
            self._w,
            tr("Export diagnostic bundle", "MainWindow"),
            preview + "\n\n" + tr("Write the bundle now?", "MainWindow"),
        ):
            return
        default_name = f"mdu-diagnostics-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self._w,
            tr("Save diagnostic bundle", "MainWindow"),
            default_name,
            "Zip archives (*.zip)",
        )
        if not path:
            return
        ok, message = create_bundle(
            path,
            self._w._current_settings_dict(),
            self._w.queue_manager.queue_items,
        )
        if not ok:
            QMessageBox.critical(
                self._w,
                tr("Export diagnostic bundle", "MainWindow"),
                message,
            )
            return
        self._w._toast(
            tr("Diagnostic bundle saved to {path}.", "MainWindow").format(
                path=Path(path).name,
            ),
            "success",
        )

    def _cleanup_orphaned_partials(self) -> None:
        """Item 12: scan the current download folder for .part / .ytdl /
        .aria2 files not owned by any queue item, present the list, and
        delete on confirmation.

        Reuses the same ownership-detection logic as
        _clear_partial_download_files via
        QueueManager.find_orphaned_partials. Safe by construction: an
        item whose template can't be anchored (no %(title)s and no
        file_path) contributes nothing to the owned set, so a partial
        that might belong to it is never flagged as orphaned."""
        folder = self._w.folder_edit.text().strip()
        if not folder:
            QMessageBox.warning(
                self._w,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("Set a download folder first.", "MainWindow"),
            )
            return
        from pathlib import Path as _Path

        if not _Path(folder).is_dir():
            QMessageBox.warning(
                self._w,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("The download folder doesn't exist:\n{folder}", "MainWindow").format(folder=folder),
            )
            return

        orphans = self._w.queue_manager.find_orphaned_partials(folder)
        if not orphans:
            QMessageBox.information(
                self._w,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("No orphaned partial files were found in:\n{folder}", "MainWindow").format(folder=folder),
            )
            return

        # Truncate the list for readability but show the full count.
        preview_lines = [f"  \u2022 {p}" for p in orphans[:20]]
        if len(orphans) > 20:
            preview_lines.append(tr("  \u2026 and {count} more", "MainWindow").format(count=len(orphans) - 20))
        message = tr(
            "Found {count} orphaned partial file(s) in:\n{folder}\n\n"
            "{preview}\n\n"
            "These files don't belong to any item currently in the queue. "
            "Deleting them frees space but means a future download of the "
            "same video will start from scratch instead of resuming.",
            "MainWindow",
        ).format(
            count=len(orphans),
            folder=folder,
            preview="\n".join(preview_lines),
        )
        if not _confirm_plain(self._w, tr("Delete Orphaned Partial Files", "MainWindow"), message):
            return

        deleted, errors = self._w.queue_manager.delete_orphaned_partials(orphans)
        self._w.log(
            f"Orphaned partial cleanup: deleted {deleted} of "
            f"{len(orphans)} file(s)" + (f" ({len(errors)} error(s))" if errors else "")
        )
        if errors:
            QMessageBox.warning(
                self._w,
                tr("Clean Up Partial Files", "MainWindow"),
                tr(
                    "Deleted {deleted} of {total} file(s). {error_count} could not be removed:\n\n{first_error}",
                    "MainWindow",
                ).format(
                    deleted=deleted,
                    total=len(orphans),
                    error_count=len(errors),
                    first_error=errors[0],
                ),
            )
        else:
            QMessageBox.information(
                self._w,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("Deleted {count} orphaned partial file(s).", "MainWindow").format(count=deleted),
            )

    def _build_settings_page(self) -> QWidget:
        """Phase 5: the middle nav column is gone. Categories are tabs at
        the top of the page, so Settings no longer forms a three-column
        layout (main sidebar + settings nav + settings content)."""
        root = QWidget()
        root.setObjectName("pageRoot")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(12)

        self._w.settings_search_edit = QLineEdit()
        self._w.settings_search_edit.setClearButtonEnabled(True)
        self._w.settings_search_edit.setPlaceholderText(
            tr("Search settings (proxy, subtitles, notifications...)", "MainWindow")
        )
        self._w.settings_search_edit.setAccessibleName(tr("Search settings", "MainWindow"))
        self._w.settings_search_edit.textChanged.connect(self._w._on_settings_search)
        self._w.settings_search_edit.returnPressed.connect(self._w._next_settings_search_hit)
        outer.addWidget(self._w.settings_search_edit)

        scope_note = QLabel(
            tr(
                "These are defaults for every new download. To change one download only, use Advanced options "
                "on the Add page, or the options on its card.",
                "MainWindow",
            )
        )
        scope_note.setObjectName("settingsScopeNote")
        scope_note.setProperty("role", "muted")
        scope_note.setWordWrap(True)
        outer.addWidget(scope_note)

        self._w.settings_tabs = SettingsCategories()
        # L13a: key the row-lookup dict by the stable English ID, not
        # the translated display string. _show_settings_category is
        # called with a fixed English name ("Developer", from
        # _show_developer_log and the AdvancedOptions dialog's
        # "Open diagnostics" button); if the tab label were
        # tr("Developer") and the dict keyed by that, a loaded
        # translator would change the key and the lookup would silently
        # return None. Keying by ID and translating only for display
        # keeps lookups working regardless of active language.
        categories = (
            ("General", self._w._build_general_settings),
            ("Downloads", self._w._build_download_settings),
            ("Network", self._w._build_network_settings),
            ("Authentication", self._w._build_authentication_settings),
            ("Appearance", self._w._build_appearance_settings),
            ("Automation", self._w._build_automation_settings),
            ("Notifications", self._w._build_notifications_settings),
            ("Privacy", self._w._build_privacy_settings),
            ("Dependencies", self._w._build_dependencies_settings),
            ("Developer", self._w._build_developer_settings),
        )
        self._w._settings_category_rows = {}
        for stable_id, builder in categories:
            self._w._settings_category_rows[stable_id] = self._w.settings_tabs.count()
            page = builder()
            self._w._add_reset_button(page, stable_id)
            self._w.settings_tabs.addTab(
                page,
                tr(stable_id, "SettingsNavigation"),
                stable_id,
            )
        self._w.settings_tabs.currentChanged.connect(lambda _row: self._w._refresh_settings_marks())
        self._w._refresh_settings_marks()

        outer.addWidget(self._w.settings_tabs, 1)
        return root

    def _refresh_settings_marks(self) -> None:
        from core.base import validate_settings
        from ui.window.settings_nav import CATEGORY_KEYS, changed_keys

        defaults = validate_settings({})
        changed = {
            cid for cid, keys in CATEGORY_KEYS.items() if changed_keys(self._w._current_settings_dict(), defaults, keys)
        }
        self._w.settings_tabs.set_changed(changed)

    def _settings_tab_texts(self) -> dict:
        """Lower-cased searchable text of every settings tab: labels,
        checkbox and button captions, group titles, placeholders and
        tooltips. Built once, on first use."""
        cached = getattr(self._w, "_settings_text_cache", None)
        if cached is not None:
            return cached
        texts = {}
        for stable_id, row in self._w._settings_category_rows.items():
            page = self._w.settings_tabs.widget(row)
            parts = [stable_id, tr(stable_id, "SettingsNavigation")]
            for w in page.findChildren(QWidget):
                for getter in ("text", "title", "placeholderText"):
                    fn = getattr(w, getter, None)
                    if callable(fn):
                        try:
                            value = fn()
                        except Exception:  # noqa: BLE001
                            continue
                        if isinstance(value, str) and value:
                            parts.append(value)
                if w.toolTip():
                    parts.append(w.toolTip())
            texts[stable_id] = " ".join(parts).lower()
        self._w._settings_text_cache = texts
        return texts

    def _settings_search_matches(self, query: str) -> list:
        query = (query or "").strip().lower()
        if not query:
            return []
        texts = self._w._settings_tab_texts()
        words = query.split()
        return [
            stable_id
            for stable_id, _ in sorted(
                self._w._settings_category_rows.items(),
                key=lambda kv: kv[1],
            )
            if all(word in texts.get(stable_id, "") for word in words)
        ]

    def _on_settings_search(self, text: str) -> None:
        hits = self._w._settings_search_matches(text)
        self._w._settings_search_hits = hits
        bar = self._w.settings_tabs.tabBar()
        for stable_id, row in self._w._settings_category_rows.items():
            label = tr(stable_id, "SettingsNavigation")
            bar.setTabText(row, ("\u2022 " + label) if stable_id in hits else label)
        if hits:
            current_id = next(
                (
                    sid
                    for sid, row in self._w._settings_category_rows.items()
                    if row == self._w.settings_tabs.currentIndex()
                ),
                None,
            )
            if current_id not in hits:
                self._w._show_settings_category(hits[0])
        elif text.strip():
            self._w.statusBar().showMessage(tr("No settings match that search.", "MainWindow"), 3000)

    def _focus_settings_search(self) -> None:
        self._w._show_page("settings")
        self._w.settings_search_edit.setFocus()
        self._w.settings_search_edit.selectAll()

    def _save_subscriptions(self) -> None:
        if not save_subscriptions(self._w.subscriptions):
            logger.warning("Could not save subscriptions")

    def _find_subscription(self, sub_id: str):
        return next((s for s in self._w.subscriptions if s["id"] == sub_id), None)

    def _open_library_view(self) -> None:
        self._w._show_page("history")
        self._w.history_widget._switch_view(self._w.history_widget.VIEW_GRID)

    def _open_subscriptions(self, default_url: str = "") -> None:
        from ui.dialogs.dialogs import SubscriptionsDialog

        if not default_url:
            clip = QApplication.clipboard().text().strip() if QApplication.clipboard() else ""
            default_url = clip if clip.startswith(("http://", "https://")) and "\n" not in clip else ""
        dialog = SubscriptionsDialog(self._w.subscriptions, self._w, default_url=default_url)
        dialog.check_now_requested.connect(lambda sid: self._w._check_subscription(sid, manual=True))
        dialog.review_requested.connect(self._w._review_subscription)
        if dialog.exec():
            self._w.subscriptions = merge_user_edits(self._w.subscriptions, dialog.subscriptions())
            self._w._save_subscriptions()
            QTimer.singleShot(1000, self._w._check_due_subscriptions)

    def _check_due_subscriptions(self) -> None:
        if self._w._sub_check_running:
            return
        now = time.time()
        for sub in self._w.subscriptions:
            if is_due(sub, now):
                self._w._check_subscription(sub["id"])
                return

    def _check_subscription(self, sub_id: str, manual: bool = False) -> None:
        sub = self._w._find_subscription(sub_id)
        if sub is None or self._w._sub_check_running:
            return
        self._w._sub_check_running = True
        try:
            cookie_opts = self._w.options_panel.cookie_ydl_options()
        except Exception:  # noqa: BLE001
            cookie_opts = None
        run_in_background(
            check_subscription,
            dict(sub),
            cookie_opts,
            on_done=lambda result, sid=sub_id: self._w._on_subscription_checked(sid, result, manual),
            on_error=lambda err, sid=sub_id: self._w._on_subscription_checked(sid, None, manual),
        )

    def _on_subscription_checked(self, sub_id: str, result, manual: bool = False) -> None:
        self._w._sub_check_running = False
        live = self._w._find_subscription(sub_id)
        if live is None or not result:
            QTimer.singleShot(1000, self._w._check_due_subscriptions)
            return
        updated, added = result
        for key in ("seen", "pending", "initialized", "last_checked", "last_error", "found_total"):
            live[key] = updated.get(key, live.get(key))
        self._w._save_subscriptions()
        if added:
            if live["mode"] == "queue" and self._w._start_subscription_queue(live):
                pass
            else:
                self._w._toast(
                    tr("{n} new video(s) from {name}", "MainWindow").format(n=len(live["pending"]), name=live["name"]),
                    "info",
                    tr("Review", "MainWindow"),
                    lambda sid=sub_id: self._w._review_subscription(sid),
                    15000,
                )
        elif manual:
            if live["last_error"]:
                self._w._toast(
                    tr("Couldn't check {name}: {error}", "MainWindow").format(
                        name=live["name"], error=live["last_error"]
                    ),
                    "warning",
                )
            else:
                self._w._toast(tr("No new videos from {name}.", "MainWindow").format(name=live["name"]))
        QTimer.singleShot(1000, self._w._check_due_subscriptions)

    def _review_subscription(self, sub_id: str) -> None:
        """Put the waiting videos in the link box so they can be looked over."""
        sub = self._w._find_subscription(sub_id)
        if sub is None or not sub["pending"]:
            return
        urls = [p["url"] for p in sub["pending"]]
        self._w.url_text.add_urls(urls)
        sub["pending"] = []
        self._w._save_subscriptions()
        self._w._show_page("download")

    def _start_subscription_queue(self, sub: dict) -> bool:
        """Automatic mode: only when the link box is idle, so it never
        mixes with something the user is working on. False means the caller
        should fall back to telling the user."""
        if (
            self._w.url_text.toPlainText().strip()
            or self._w._checking_count > 0
            or self._w.video_tabs
            or self._w._sub_auto_queue
        ):
            return False
        urls = [p["url"] for p in sub["pending"]]
        if not urls or not self._w.url_text.add_urls(urls):
            return False
        self._w._sub_auto_queue = (sub["id"], time.time() + 180)
        return True
