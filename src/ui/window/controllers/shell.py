"""ShellMixin: part of DownloaderWindow (see main.py).

Split out of main.py so no single file holds the whole window."""

from PySide6.QtCore import QByteArray
from PySide6.QtGui import (
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
)

from core.base import (
    logger,
    tr,
)
from core.system import suppressed
from ui.toolkit.kit import _extract_urls_from_mime
from ui.window.main_parts import _NAV_ITEMS
from ui.window.main_support import DEFAULT_WINDOW_SIZE, MIN_WINDOW_SIZE


class ShellController:
    """One slice of DownloaderWindow's methods; DownloaderWindow inherits them all."""

    def __init__(self, window):
        self._w = window

    def _install_shortcuts(self) -> None:
        """Window-level shortcuts for the app's primary actions, so a
        user can reach everything without a mouse. Registered on the
        window (not on the menus) so they work regardless of which
        child widget has focus."""
        self._w._shortcut_objects: list[QShortcut] = []
        self._w._bind_shortcuts()
        QShortcut(QKeySequence("Escape"), self._w, self._w._escape_current_page)

    def _shortcut_handlers(self) -> dict:
        handlers = {
            "url.focus": self._w._focus_url_box,
            "download.focus": self._w._focus_download_button,
            "filter.focus": self._w._focus_page_filter,
            "palette": self._w._open_command_palette,
            "dropzone": self._w._toggle_drop_zone,
            "shortcuts": self._w._edit_shortcuts,
            "deps.check": self._w._manual_dependency_check,
        }
        for name, _icon, _label in _NAV_ITEMS:
            handlers[f"go.{name}"] = lambda n=name: self._w._show_page(n)
        return handlers

    def _bind_shortcuts(self) -> None:
        """(Re)create the window shortcuts from the defaults plus the person's changes."""
        from core import shortcuts

        for old in getattr(self._w, "_shortcut_objects", []):
            old.setEnabled(False)
            old.setParent(None)
            old.deleteLater()
        self._w._shortcut_objects = []
        bindings = shortcuts.effective(self._w.settings.get("shortcuts"))
        for action, handler in self._w._shortcut_handlers().items():
            key = bindings.get(action)
            if key:
                self._w._shortcut_objects.append(QShortcut(QKeySequence(key), self._w, handler))

    def _edit_shortcuts(self) -> None:
        from ui.dialogs.shortcuts_dialog import edit_shortcuts

        changes = edit_shortcuts(self._w, self._w.settings.get("shortcuts"))
        if changes is None:
            return
        self._w.settings["shortcuts"] = changes
        self._w._bind_shortcuts()

    def _focus_url_box(self) -> None:
        self._w._show_page("download")
        self._w.url_text.setFocus()

    def _focus_download_button(self) -> None:
        self._w._show_page("download")
        if self._w.add_all_btn.isEnabled():
            self._w.add_all_btn.setFocus()

    def _focus_page_filter(self) -> None:
        current = self._w.pages.currentIndex()
        if current == self._w._nav_rows["queue"]:
            self._w.queue_widget.filter_edit.setFocus()
            self._w.queue_widget.filter_edit.selectAll()
        elif current == self._w._nav_rows["history"]:
            self._w.history_widget.search_edit.setFocus()
            self._w.history_widget.search_edit.selectAll()

    def _escape_current_page(self) -> None:
        """Progressive 'back out': each press undoes one level of the
        current page's state (filter -> selection -> nothing)."""
        current = self._w.pages.currentIndex()
        if current == self._w._nav_rows["queue"]:
            if self._w.queue_widget.filter_edit.text():
                self._w.queue_widget.filter_edit.clear()
                return
        if current == self._w._nav_rows["history"]:
            if self._w.history_widget.search_edit.text():
                self._w.history_widget.search_edit.clear()
                return
        if current == self._w._nav_rows["download"]:
            if self._w._selected_url is not None:
                self._w._selected_url = None
                self._w._on_selection_changed()
                return

    def _current_page_name(self) -> str:
        row = self._w.nav_list.currentRow() if hasattr(self._w, "nav_list") else -1
        for name, index in getattr(self._w, "_nav_rows", {}).items():
            if index == row:
                return name
        return "download"

    def _restore_window_state(self) -> None:
        """Re-apply the saved size/position and last page. Qt's
        restoreGeometry moves a window that was on a now-missing monitor
        back onto a visible screen; anything malformed is ignored."""
        try:
            text = self._w.settings.get("window_geometry") or ""
            if text:
                data = QByteArray.fromBase64(text.encode("ascii"))
                if self._w.restoreGeometry(data):
                    self._w.resize(
                        max(self._w.width(), MIN_WINDOW_SIZE[0]),
                        max(self._w.height(), MIN_WINDOW_SIZE[1]),
                    )
            page = self._w.settings.get("last_page")
            if page in self._w._nav_rows:
                self._w._show_page(page)
        except Exception as error:  # noqa: BLE001
            logger.warning(f"Could not restore window state: {error}")

    def dropEvent(self, event) -> None:
        """Links, text or .txt files dropped anywhere on the window go
        into the URL box and the Download page opens."""
        self._w.statusBar().clearMessage()
        urls = _extract_urls_from_mime(event.mimeData())
        if not urls:
            self._w._toast(tr("No links found in what you dropped.", "MainWindow"), "warning")
            event.acceptProposedAction()
            return
        event.acceptProposedAction()
        added = self._w.url_text.add_urls(urls)
        self._w._show_page("download")
        if added:
            self._w._toast(tr("Added {n} link(s).", "MainWindow").format(n=added))
        else:
            self._w._toast(tr("Those links are already in the box.", "MainWindow"))

    def _initial_window_size(self) -> tuple:
        """Largest sensible default that still fits the current screen."""
        screen = QApplication.primaryScreen()
        if screen is None:
            return DEFAULT_WINDOW_SIZE
        available = screen.availableGeometry()
        width = min(DEFAULT_WINDOW_SIZE[0], int(available.width() * 0.9))
        height = min(DEFAULT_WINDOW_SIZE[1], int(available.height() * 0.9))
        return max(width, MIN_WINDOW_SIZE[0]), max(height, MIN_WINDOW_SIZE[1])

    def _publish_default_proxy(self, *_args) -> None:
        """Let RSS polling and .torrent fetching use the proxy typed in the options panel."""
        from core.net.netpolicy import set_default_proxy

        set_default_proxy(self._w.options_panel.proxy())

    def _sync_proxy_pool(self, *_args) -> None:
        """Build the proxy pool from the proxy box: two or more usable proxies make a pool, otherwise none."""
        from core.net.proxy_pool import ProxyPool

        try:  # F33: the policy and the per-site rules travel with the proxy box
            panel = self._w.options_panel
            self._w._core_queue_manager.set_proxy_policy(panel.proxy_policy(), panel.proxy_rules())
        except Exception:  # noqa: BLE001 - never let a typo in the rules break the window
            suppressed.note("proxy policy sync")

        try:
            proxies = self._w.options_panel.proxy_list()
        except Exception:  # noqa: BLE001 - never let a typo in the box break the window
            proxies = []
        current = self._w._core_queue_manager.proxy_pool
        if len(proxies) < 2:
            self._w._core_queue_manager.proxy_pool = None
        elif current is None or current.proxies != proxies:  # keep the failure memory while the list is unchanged
            self._w._core_queue_manager.proxy_pool = ProxyPool(proxies)
