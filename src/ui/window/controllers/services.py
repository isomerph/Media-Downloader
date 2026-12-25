"""ServicesMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""

import time
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    APP_NAME,
    WATCH_FOLDER_POLL_MS,
    WATCH_FOLDER_URL_RE,
    __version__,
    tr,
)
from core.utils import (
    format_size,
    normalize_url,
)
from ui.system.tools import run_in_background
from ui.window.main_helpers import (
    _extract_mdu_scheme_url,
)

WATCH_FOLDER_SETTLE_SECONDS = 2.0


class ServicesController:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    def __init__(self, window):
        self._w = window

    def _api_controller(self):
        if getattr(self._w, "_api", None) is None:
            from ui.system.tools import ApiController

            self._w._api = ApiController(self._w)
            QApplication.instance().aboutToQuit.connect(self._w._api.shutdown)
        return self._w._api

    def _on_api_toggled(self, checked: bool) -> None:
        port = int(self._w.settings.get("api_port", 8765) or 8765)
        error = self._api_controller().apply(checked, port)
        if error:
            self._w.log(error)
            self._w._toast(error, "error")
            blocker = self._w.api_check.blockSignals(True)
            self._w.api_check.setChecked(False)
            self._w.api_check.blockSignals(blocker)
        elif checked:
            self._w.log(f"Local API listening on {self._w._api.url}")

    def _install_browser_integration(self) -> None:
        """Register the native host, turn the local API on, and show how to load the extension."""
        from core.base import APP_DATA_DIR
        from core.system import integration as browser_integration

        try:
            browser_integration.install(APP_DATA_DIR)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self._w, tr("Browser integration", "MainWindow"), str(exc))
            return
        self._w.api_check.setChecked(True)
        folder = browser_integration.extension_dir()
        QMessageBox.information(
            self._w,
            tr("Browser integration", "MainWindow"),
            tr(
                "The app side is ready and the local API is on.\n\nNow add the extension from this folder:\n{folder}\n\n"
                'Chrome / Edge / Brave: open the extensions page, switch on Developer mode, choose "Load unpacked" and '
                'pick that folder.\nFirefox: open about:debugging, choose "This Firefox" > "Load Temporary Add-on" and '
                "pick manifest.json in that folder.",
                "MainWindow",
            ).replace("{folder}", str(folder)),
        )

    def _build_associations_row(self) -> QWidget:
        """Which links and files open in this app, with the two buttons that change it (Windows only)."""
        from core.system import associations

        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        title = QLabel(tr("Open magnet links, .torrent files and mdu:// links with this app:", "MainWindow"))
        title.setWordWrap(True)
        head.addWidget(title, 1)
        self._w.assoc_register_btn = QPushButton(tr("Register", "MainWindow"))
        self._w.assoc_register_btn.setToolTip(
            tr(
                "Adds this app to Windows' Default apps list and claims every type nobody has chosen yet. Needs no administrator rights.",
                "MainWindow",
            )
        )
        self._w.assoc_register_btn.clicked.connect(self._register_associations)
        head.addWidget(self._w.assoc_register_btn)
        self._w.assoc_default_btn = QPushButton(tr("Open Default apps", "MainWindow"))
        self._w.assoc_default_btn.setToolTip(
            tr(
                "Windows keeps the last choice you made for each type. Open the page where you can pick this app.",
                "MainWindow",
            )
        )
        self._w.assoc_default_btn.clicked.connect(self._open_default_apps)
        head.addWidget(self._w.assoc_default_btn)
        col.addLayout(head)
        self._w.assoc_status_label = QLabel()
        self._w.assoc_status_label.setWordWrap(True)
        self._w.assoc_status_label.setProperty("role", "caption")
        col.addWidget(self._w.assoc_status_label)
        supported = associations.supported()
        self._w.assoc_register_btn.setEnabled(supported)
        self._w.assoc_default_btn.setEnabled(supported)
        self._refresh_associations()
        return box

    def _refresh_associations(self) -> None:
        from core.system import associations

        if not associations.supported():
            self._w.assoc_status_label.setText(tr("Available on Windows.", "MainWindow"))
            return
        current = associations.status()
        parts = []
        for key, label in associations.labels():
            parts.append(("\u2713 " if current.get(key) else "\u2717 ") + tr(label, "MainWindow"))
        text = "    ".join(parts)
        if not all(current.values()):
            text += "\n" + tr(
                "A cross means another program is set for that type. Use Open Default apps and pick this app.",
                "MainWindow",
            )
        self._w.assoc_status_label.setText(text)

    def _register_associations(self) -> None:
        from core.system import associations

        try:
            current = associations.register()
        except OSError as exc:
            QMessageBox.warning(self._w, tr("Links and files", "MainWindow"), str(exc))
            return
        self._refresh_associations()
        if all(current.values()):
            self._w._toast(
                tr("Magnet links, .torrent files and mdu:// links now open in this app.", "MainWindow"), "success"
            )
        else:
            self._w._toast(
                tr(
                    "Registered. Windows still uses another program for some types: open Default apps to switch.",
                    "MainWindow",
                ),
                "warning",
            )

    def _open_default_setup(self) -> None:
        from core.base import save_settings
        from ui.dialogs.setup_dialog import DefaultSetupDialog

        dialog = DefaultSetupDialog(self._w.settings, save_settings, self._w, on_changed=self._after_default_setup)
        dialog.exec()

    def _apply_global_hotkey(self) -> str:
        """(Re)register the hotkey from the settings. Returns "" or the reason it could not be used."""
        from ui.system.hotkey import GlobalHotkey

        if getattr(self._w, "_hotkey", None) is None:
            self._w._hotkey = GlobalHotkey(self._hotkey_add_clipboard)
            QApplication.instance().aboutToQuit.connect(self._w._hotkey.unregister)
        text = self._w.settings.get("global_hotkey", "")
        if not text:
            self._w._hotkey.unregister()
            return ""
        error = self._w._hotkey.register(text)
        if error:
            self._w.log(f"Hotkey: {error}")
        return error

    def _configure_hotkey(self) -> None:
        from core.base import save_settings
        from ui.system.hotkey import DEFAULT_HOTKEY, parse_hotkey

        current = self._w.settings.get("global_hotkey", "")
        text, ok = QInputDialog.getText(
            self._w,
            tr("Hotkey to add the copied link", "MainWindow"),
            tr(
                "Copy a link anywhere, press this key combination, and it is added to the queue without opening the "
                "window. Example: {example}. Leave empty to turn it off.",
                "MainWindow",
            ).format(example=DEFAULT_HOTKEY),
            text=current or DEFAULT_HOTKEY,
        )
        if not ok:
            return
        text = text.strip()
        if text and parse_hotkey(text) is None:
            QMessageBox.warning(
                self._w,
                tr("Hotkey", "MainWindow"),
                tr("Use Ctrl, Alt or Win plus a letter, digit or F-key.", "MainWindow"),
            )
            return
        self._w.settings["global_hotkey"] = text
        error = self._apply_global_hotkey()
        if error:
            self._w.settings["global_hotkey"] = current
            self._apply_global_hotkey()
            QMessageBox.warning(self._w, tr("Hotkey", "MainWindow"), error)
            return
        save_settings(self._w.settings)
        self._w._toast(
            tr("Hotkey is on: {k}", "MainWindow").format(k=text) if text else tr("Hotkey is off.", "MainWindow"),
            "success",
        )
        from ui.system.hotkey import altgr_risk

        if text and altgr_risk(text):
            self._w._toast(
                tr(
                    "On some keyboard layouts Ctrl+Alt is the AltGr key, so this combination can stop that "
                    "character from being typed. If that happens, pick another combination.",
                    "MainWindow",
                ),
                "warning",
            )

    def _hotkey_add_clipboard(self) -> list:
        """The hotkey was pressed: queue the links on the clipboard. Never raises or focuses the window."""
        from core.utils import extract_urls_from_text
        from ui.system.tools import WindowBackend

        try:
            text = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            text = ""
        urls = [
            u
            for u in extract_urls_from_text(text)
            if u.lower().startswith(("http://", "https://")) and self._w._url_allowed(u)
        ]
        if not urls:
            self._w._show_notification(
                APP_NAME, tr("No web link on the clipboard. Copy a link, then press the hotkey.", "MainWindow"), False
            )
            return []
        return WindowBackend(self._w).add_urls(urls, None)

    def _after_default_setup(self) -> None:
        """The setup turned the local API on in the settings; make the checkbox (and so the server) follow,
        otherwise the next settings save would read the old checkbox and turn it off again."""
        if self._w.settings.get("api_enabled") and not self._w.api_check.isChecked():
            self._w.api_check.setChecked(True)
        self._refresh_associations_safe()

    def _make_default_after_wizard(self) -> None:
        """The user ticked "make default" in the first-run wizard: do it, then show what is left (the extension)."""
        from core.base import APP_DATA_DIR, save_settings
        from core.system import defaults

        errors = defaults.apply_fixes(self._w.settings, APP_DATA_DIR)
        save_settings(self._w.settings)
        self._after_default_setup()
        if errors:
            self._w.log("Default setup: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))
        self._open_default_setup()

    def _set_lan_access(self, enabled: bool) -> str:
        """Switch network access for paired phones on or off. Returns an error text or ''.
        The setting is only kept when the server accepted it."""
        from core.base import save_settings

        previous = bool(self._w.settings.get("lan_enabled", False))
        self._w.settings["lan_enabled"] = bool(enabled)
        port = int(self._w.settings.get("api_port", 8765) or 8765)
        if enabled and not self._w.api_check.isChecked():
            self._w.api_check.setChecked(True)  # toggling starts the server with the new setting
            error = "" if self._w.api_check.isChecked() else tr("The local API could not start.", "MainWindow")
        else:
            error = self._api_controller().apply(self._w.api_check.isChecked(), port)
        if error:
            self._w.settings["lan_enabled"] = previous
        save_settings(self._w.settings)
        return error

    def _set_lan_https(self, enabled: bool) -> str:
        """Encrypt (or not) the network access. Returns an error text or ''; the setting is kept only if it worked."""
        from core.base import save_settings

        previous = bool(self._w.settings.get("lan_https", False))
        self._w.settings["lan_https"] = bool(enabled)
        port = int(self._w.settings.get("api_port", 8765) or 8765)
        error = self._api_controller().apply(self._w.api_check.isChecked(), port)
        if error:
            self._w.settings["lan_https"] = previous
            self._api_controller().apply(self._w.api_check.isChecked(), port)
        save_settings(self._w.settings)
        return error

    def _set_local_links(self, enabled: bool) -> None:
        from core.base import save_settings

        self._w.settings["api_allow_local_links"] = bool(enabled)
        save_settings(self._w.settings)

    def _lan_fingerprint(self) -> str:
        from core.net import pairing

        try:
            return pairing.certificate_fingerprint(self._api_controller().tls_files()[0])
        except (RuntimeError, OSError, ValueError):
            return ""

    def _open_pairing(self) -> None:
        from ui.dialogs.reach_dialogs import PairDialog

        controller = self._api_controller()
        port = int(self._w.settings.get("api_port", 8765) or 8765)
        PairDialog(
            controller.pairing,
            port,
            bool(self._w.settings.get("lan_enabled", False)),
            self._set_lan_access,
            self._w,
            https_on=(controller.secure if controller.server else bool(self._w.settings.get("lan_https", False))),
            set_https=self._set_lan_https,
            fingerprint=self._lan_fingerprint,
            local_links_on=bool(self._w.settings.get("api_allow_local_links", False)),
            set_local_links=self._set_local_links,
        ).exec()

    def _open_privacy(self) -> None:
        from core.base import APP_DATA_DIR, load_stats
        from core.system import integration
        from ui.dialogs.reach_dialogs import PrivacyDialog

        PrivacyDialog(integration.extension_dir() / "manifest.json", load_stats(), APP_DATA_DIR, self._w).exec()

    def _refresh_associations_safe(self) -> None:
        if hasattr(self._w, "assoc_status_label"):
            self._refresh_associations()

    def _check_default_setup(self) -> None:
        """A quiet health check after start: repair what is ours and stale, remind at most once a day."""
        from core.base import APP_DATA_DIR, save_settings
        from core.system import defaults

        try:
            repaired = defaults.repair(self._w.settings, APP_DATA_DIR)
            if repaired:
                self._w.log("Repaired default-download-manager setup: " + ", ".join(repaired))
            from ui.dialogs.setup_dialog import maybe_nag

            maybe_nag(self._w, self._w.settings, save_settings)
        except Exception as exc:  # noqa: BLE001 - a health check must never break startup
            self._w.log(f"Default setup check skipped: {exc}")

    def _open_default_apps(self) -> None:
        from core.system import associations

        if not associations.open_default_apps():
            self._w._toast(tr("Could not open Windows Settings.", "MainWindow"), "error")

    def _copy_api_token(self) -> None:
        QApplication.clipboard().setText(self._api_controller().token)
        self._w._toast(tr("API token copied.", "MainWindow"), "info")

    def _rotate_api_token(self) -> None:
        answer = QMessageBox.question(
            self._w,
            tr("New API token", "MainWindow"),
            tr(
                "Make a new API token?\n\nThe old one stops working at once. The token gives full control of the "
                "downloader on this computer, so replace it in every script, browser extension and AI-assistant "
                "setup that uses it. Paired phones are not affected.",
                "MainWindow",
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if self._api_controller().rotate_token():
            self._w._toast(tr("New API token made. Use Copy API token to get it.", "MainWindow"), "info")
        else:
            self._w._toast(tr("Could not save a new API token; the old one still works.", "MainWindow"), "error")

    def _on_clipboard_monitor_toggled(self, checked: bool) -> None:
        if checked:
            try:
                self._w._last_seen_clipboard = QApplication.clipboard().text()
            except Exception:  # noqa: BLE001
                self._w._last_seen_clipboard = ""
            self._w._clipboard_timer.start(1200)
            self._w.log("Clipboard watching enabled - copy a video link to auto-add it.")
        else:
            self._w._clipboard_timer.stop()

    def _poll_clipboard(self) -> None:
        try:
            current = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            current = self._w._last_seen_clipboard
        if current != self._w._last_seen_clipboard:
            self._w._last_seen_clipboard = current
            candidate = current.strip()
            mdu_target = _extract_mdu_scheme_url(candidate)
            if mdu_target:
                if normalize_url(mdu_target) not in self._w._ignored_urls and self._w._url_allowed(mdu_target):
                    self._w._insert_url_line(mdu_target)
                    self._w.log(f"Clipboard: added {mdu_target} (from mdu:// link)")
                    self._w._toast(
                        tr("Added from clipboard: {url}", "MainWindow").format(url=mdu_target),
                        "info",
                    )
                return
            already_in_box = candidate in self._w.url_text.toPlainText()
            if already_in_box:
                return
            for url in self._w._extract_url_candidates(candidate):
                if normalize_url(url) in self._w._ignored_urls:
                    continue
                if not self._w._url_allowed(url):
                    self._w.log(f"Clipboard: blocked by URL host rules: {url}")
                    continue
                if self._w.history_widget.url_in_history(url):
                    self._w.log(f"Clipboard: {url} was already downloaded before - added anyway, remove if not wanted.")
                self._w._insert_url_line(url)
                self._w.log(f"Clipboard: added {url}")
                self._w._toast(
                    tr("Added from clipboard: {url}", "MainWindow").format(url=url),
                    "info",
                )

    def _browse_watch_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self._w, "Choose folder to watch", self._w.watch_folder_edit.text())
        if path:
            self._w.watch_folder_edit.setText(path)

    def _on_watch_folder_toggled(self, checked: bool) -> None:
        self._w.watch_folder_edit.setEnabled(checked)
        self._w.watch_folder_browse_btn.setEnabled(checked)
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
        self._w._watch_folder_seen.clear()
        self._refresh_watch_folder_timer()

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
        self._w._qnetinfo = info
        info.isMeteredChanged.connect(self._on_metered_changed)
        # The "Pause on metered" checkbox is created disabled (its
        # setEnabled call in _build_automation_box ran while
        # `_qnetinfo` was still None, i.e. before this method had a
        # chance to detect whether the backend supports the feature).
        # Now that detection has succeeded, enable the checkbox so
        # the user can actually tick it. Only the *enabled* state
        # depends on detection — the *checked* state is restored
        # separately further down in __init__.
        if hasattr(self._w, "pause_on_metered_check"):
            self._w.pause_on_metered_check.setEnabled(True)
        # Apply the initial state so a user who launched on an already-
        # metered connection sees the hold immediately.
        if self._w.settings.get("pause_on_metered", False) and info.isMetered():
            self._w.queue_manager.set_metered_hold(True)

    def _on_metered_changed(self, metered: bool) -> None:
        if not self._w.settings.get("pause_on_metered", False):
            return
        self._w.queue_manager.set_metered_hold(metered)
        if metered:
            self._w.log("Connection is metered; holding the queue.")
        else:
            self._w.log("Connection is no longer metered; releasing the queue.")

    def _check_battery(self) -> None:
        """Hold the queue while on battery (when the setting is on); run by a timer and when the setting changes."""
        from core.utils import on_battery

        enabled = bool(self._w.settings.get("pause_on_battery", False))
        if enabled and getattr(self._w, "_battery_timer", None) is None:
            from PySide6.QtCore import QTimer

            self._w._battery_timer = QTimer(self._w)
            self._w._battery_timer.setInterval(30_000)
            self._w._battery_timer.timeout.connect(self._check_battery)
            self._w._battery_timer.start()
        self._w.queue_manager.set_battery_hold(enabled and on_battery())

    def _on_pause_on_battery_toggled(self, checked: bool) -> None:
        self._w.settings["pause_on_battery"] = bool(checked)
        self._check_battery()

    def _on_pause_on_metered_toggled(self, checked: bool) -> None:
        self._w.settings["pause_on_metered"] = bool(checked)
        if self._w._qnetinfo is None:
            return
        if checked:
            self._w.queue_manager.set_metered_hold(self._w._qnetinfo.isMetered())
        else:
            self._w.queue_manager.set_metered_hold(False)

    def _on_webhook_event(self, event_kind: str, title: str, success: bool) -> None:
        """Fire the configured webhook (if any) for this event.

        Runs the HTTP POST on the heavy pool so a slow endpoint or an
        unreachable host can't block the GUI. The result is logged but
        never surfaced as a notification: a webhook failure is the
        user's own configuration problem and shouldn't be mixed into
        the app's normal error reporting.
        """
        url = str(self._w.settings.get("webhook_url", "") or "").strip()
        if not url or not url.startswith("https://"):
            return
        if event_kind not in (self._w.settings.get("webhook_events") or []):
            return
        payload = {
            "event": event_kind,
            "title": title,
            "success": success,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "app": APP_NAME,
            "version": __version__,
        }
        from core.downloads.services import heavy_pool

        proxy = self._w.options_panel.proxy()  # read on the GUI thread
        run_in_background(
            self._post_webhook,
            url,
            payload,
            proxy,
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

        from core.net.netpolicy import NetworkPolicy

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
            opener = NetworkPolicy.from_options(
                {"proxy": proxy}
            ).opener()  # refuses a redirect onto an internal address
            with opener.open(req, timeout=10) as resp:
                return True, getattr(resp, "status", 200)
        except urllib.error.HTTPError as error:
            error.close()  # the error owns the response body; release it
            return False, f"HTTP {error.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return False, str(error)

    def _on_webhook_done(self, event_kind: str, result) -> None:
        ok, detail = result if isinstance(result, tuple) else (False, result)
        if ok:
            self._w.log(f"Webhook: {event_kind} delivered (HTTP {detail}).")
        else:
            # Log only - a webhook failure shouldn't interrupt the user.
            self._w.log(f"Webhook: {event_kind} failed: {detail}")

    def _on_close_behavior_changed(self, _index: int) -> None:
        value = self._w.close_behavior_combo.currentData() or "tray_always"
        self._w.settings["close_behavior"] = value
        # Keep the legacy key in sync so any code that still reads it
        # (including a downgrade to an older app version) sees a
        # consistent answer.
        self._w.settings["minimize_to_tray"] = value != "quit"
        # Settings are otherwise written only on a clean exit. With "minimize to tray" the app often never
        # exits normally (killed, crashed, closed from a terminal), so the choice would silently revert.
        self._w._save_settings_now()

    def _on_completion_action_changed(self, _index: int) -> None:
        action = self._w.completion_action_combo.currentData() or "none"
        if action != "none":
            # Explicit confirmation so a user who clicked by accident
            # isn't surprised when their machine powers off later.
            verb = tr("shut down", "MainWindow") if action == "shutdown" else tr("sleep", "MainWindow")
            reply = QMessageBox.question(
                self._w,
                tr("Confirm automatic action", "MainWindow"),
                tr(
                    "When the queue finishes, the computer will {verb} "
                    "after the configured delay. You can cancel from the "
                    "banner on the Download page.\n\nEnable this?",
                    "MainWindow",
                ).format(verb=verb),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                self._w.completion_action_combo.blockSignals(True)
                self._w.completion_action_combo.setCurrentIndex(0)
                self._w.completion_action_combo.blockSignals(False)
                self._w.settings["completion_action"] = "none"
                return
        self._w.settings["completion_action"] = action

    def _on_completion_delay_changed(self, value: int) -> None:
        self._w.settings["completion_action_delay_seconds"] = int(value)

    def _on_webhook_url_changed(self, text: str) -> None:
        """Persist the webhook URL, refusing HTTP. The field's
        validation happens on every keystroke; a red border shows the
        problem but the value is still stored so a partial URL doesn't
        silently get lost."""
        value = (text or "").strip()
        # Flag non-HTTPS with a red border (same pattern as the
        # custom-speed field).
        invalid = bool(value) and not value.startswith("https://")
        self._w.webhook_url_edit.setProperty("invalid", invalid)
        self._w.webhook_url_edit.style().unpolish(self._w.webhook_url_edit)
        self._w.webhook_url_edit.style().polish(self._w.webhook_url_edit)
        # Store only well-formed values, so a stray "http://" doesn't
        # get saved and then silently used as a webhook.
        self._w.settings["webhook_url"] = value if (not value or not invalid) else ""

    def _on_webhook_events_changed(self, _checked: bool) -> None:
        self._w.settings["webhook_events"] = [
            key for key, check in self._w._webhook_event_checks.items() if check.isChecked()
        ]

    def _on_storage_warning(self, folder: str, free_bytes: int) -> None:
        """Turn the low-disk signal into a persistent banner + an
        actionable toast. Both call _open_storage_cleanup, which
        offers three non-destructive options."""
        self._w._show_banner(
            "low_disk",
            "warning",
            tr(
                "Low disk space ({free} free at {folder}).",
                "MainWindow",
            ).format(free=format_size(free_bytes), folder=folder),
            tr("Clean up...", "MainWindow"),
            lambda: self._open_storage_cleanup(folder),
        )
        self._w._toast(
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
        from ui.dialogs.dialogs import StorageCleanupDialog

        dlg = StorageCleanupDialog(
            folder,
            self._w.queue_manager,
            history=self._w.history_widget.history,
            on_changed=self._w.history_widget.save_now,
            parent=self._w,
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
        should_run = self._w.watch_folder_check.isChecked() and bool(self._w.watch_folder_edit.text().strip())
        if should_run:
            if not self._w._watch_folder_timer.isActive():
                self._w.log("Watch folder enabled - links added to files there will be queued automatically.")
                self._w._watch_folder_timer.start(WATCH_FOLDER_POLL_MS)
        else:
            self._w._watch_folder_timer.stop()

    def _poll_watch_folder(self) -> None:
        # M20: bail out early on an empty path or a path that isn't a
        # real directory. Path("").glob("*.txt") either raises or (on
        # some platforms) silently resolves to the cwd and starts
        # watching the app folder; a typo'd or deleted path was
        # quietly skipped with no indication the feature was doing
        # nothing.
        text = self._w.watch_folder_edit.text().strip()
        if not text:
            return
        folder = Path(text)
        if not folder.is_dir():
            # The folder may have been deleted or renamed after being
            # chosen. Stop the timer so we're not waking up every
            # WATCH_FOLDER_POLL_MS to do nothing; toggling the checkbox
            # or fixing the path restarts it.
            if self._w._watch_folder_timer.isActive():
                self._w._watch_folder_timer.stop()
                self._w.log(f"Watch folder stopped: {folder} is not a directory.")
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
            if self._w._watch_folder_seen.get(str(path)) == mtime:
                continue
            if time.time() - mtime < WATCH_FOLDER_SETTLE_SECONDS:
                continue  # still being written: read it on a later poll, once it has settled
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
            self._w._watch_folder_seen[str(path)] = mtime
            links = [u.rstrip(").,;'\"") for u in WATCH_FOLDER_URL_RE.findall(text)]
            links = [u for u in links if u.startswith("http")]
            links = [u for u in links if normalize_url(u) not in self._w._ignored_urls]
            links = [u for u in links if self._w._url_allowed(u)]
            if links:
                for url in links:
                    self._w._insert_url_line(url)
                self._w.log(f"Watch folder: added {len(links)} link(s) from {path.name}")
                self._w._toast(
                    tr("Added {count} link(s) from {name}", "MainWindow").format(count=len(links), name=path.name),
                    "info",
                )
