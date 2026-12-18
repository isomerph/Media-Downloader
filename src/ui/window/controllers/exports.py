"""ExportsMixin: part of DownloaderWindowParts (see main_window_parts.py).

Split out of main_window_parts.py so no single file holds the whole window."""

from pathlib import Path

from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QMessageBox,
)

from core.base import (
    _scrub_download_settings,
    load_ignored_urls,
    load_url_rules,
    save_download_profiles,
    tr,
)
from core.system.atomic_file import atomic_open


class ExportsController:
    """One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all."""

    def __init__(self, window):
        self._w = window

    def _export_urls(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self._w, tr("Export URLs", "MainWindow"), "urls.txt", tr("Text files (*.txt)", "MainWindow")
        )
        if not path:
            return
        try:
            with atomic_open(path, encoding="utf-8") as f:
                f.write(self._w.url_text.toPlainText())
            self._w.log(f"Exported URLs to {path}")
        except OSError as e:
            self._w.log(f"Export failed: {e}")

    def _export_queue_report(self, fmt: str = "") -> None:
        """Item 47: export the current queue as JSON, CSV, or HTML.

        Called from the Queue page's More menu with an explicit format.
        When invoked without one (e.g. from a future keyboard shortcut)
        a small format chooser opens.
        """
        from core.processing.media import generate_report

        if not fmt:
            formats = ["JSON", "CSV", "HTML"]
            choice, ok = QInputDialog.getItem(
                self._w,
                tr("Queue Report", "MainWindow"),
                tr("Format:", "MainWindow"),
                formats,
                0,
                False,
            )
            if not ok:
                return
            fmt = choice.lower()
        path, _ = QFileDialog.getSaveFileName(
            self._w,
            tr("Save queue report", "MainWindow"),
            f"queue-report.{fmt}",
            f"{fmt.upper()} (*.{fmt})",
        )
        if not path:
            return
        try:
            content = generate_report(self._w.queue_manager.queue_items, fmt)
        except ValueError as e:
            QMessageBox.critical(
                self._w,
                tr("Queue Report", "MainWindow"),
                str(e),
            )
            return
        try:
            with atomic_open(path, encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            QMessageBox.critical(
                self._w,
                tr("Queue Report", "MainWindow"),
                str(e),
            )
            return
        self._w.log(f"Queue report exported to {path}.")

    def _export_job_file(self) -> None:
        """Item 48: write the current URL box + panel snapshot as a
        reusable job file."""
        from core.downloads.queue_manager import export_job_file

        urls = self._w._extract_url_candidates(self._w.url_text.toPlainText())
        if not urls:
            QMessageBox.information(
                self._w,
                tr("Export Job File", "MainWindow"),
                tr("No URLs to export.", "MainWindow"),
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self._w,
            tr("Export job file", "MainWindow"),
            "batch.jobs.json",
            "JSON (*.json)",
        )
        if not path:
            return
        panel_settings = _scrub_download_settings(
            {
                "panel": self._w.options_panel.current_settings_dict(),
                "folder": self._w.folder_edit.text(),
            }
        )
        ok, message = export_job_file(path, urls, panel_settings)
        if not ok:
            QMessageBox.critical(
                self._w,
                tr("Export Job File", "MainWindow"),
                message,
            )
            return
        self._w.log(message)

    def _import_job_file(self) -> None:
        """Item 48: load URLs and options from a saved job file."""
        from core.downloads.queue_manager import import_job_file

        path, _ = QFileDialog.getOpenFileName(
            self._w,
            tr("Import job file", "MainWindow"),
            "",
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message, payload = import_job_file(path)
        if not ok or payload is None:
            QMessageBox.critical(
                self._w,
                tr("Import Job File", "MainWindow"),
                message,
            )
            return
        # Apply the options first so subsequent URL checks reflect them.
        options = payload.get("options") or {}
        panel_settings = options.get("panel") if isinstance(options, dict) else None
        if isinstance(panel_settings, dict) and panel_settings:
            self._w.options_panel.apply_settings(panel_settings)
            self._w._refresh_all_quality_options()
        # C4: the folder from an imported file used to be applied
        # silently. Since a job file is typically shared between
        # machines (that's the point of the export), the folder path
        # in it usually belongs to the *author's* filesystem, not the
        # recipient's. Ask before replacing the local folder with one
        # that may not exist and that the user didn't choose.
        if isinstance(options, dict) and options.get("folder"):
            imported_folder = str(options["folder"]).strip()
            current_folder = self._w.folder_edit.text().strip()
            if imported_folder and imported_folder != current_folder:
                reply = QMessageBox.question(
                    self._w,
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
                    self._w.folder_edit.setText(imported_folder)
                    self._w.log(f"Imported job file: folder changed to {imported_folder}.")
                else:
                    self._w.log(f"Imported job file: folder kept (job file suggested {imported_folder}).")
        # Then add the URLs. _insert_url_line deduplicates.
        added = 0
        for job in payload["jobs"]:
            before = self._w.url_text.toPlainText()
            self._w._insert_url_line(job["url"])
            if self._w.url_text.toPlainText() != before:
                added += 1
        self._w._show_page("download")
        self._w._toast(
            tr("Imported {n} job(s) from {name}.", "MainWindow").format(
                n=added,
                name=Path(path).name,
            ),
            "success",
        )
        self._w.log(message)

    def _export_everything(self) -> None:
        from core.downloads.services import export_all

        path, _ = QFileDialog.getSaveFileName(
            self._w,
            tr("Export Everything", "MainWindow"),
            "media-downloader-export.json",
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message = export_all(self._w._current_settings_dict(), path)
        if not ok:
            QMessageBox.critical(
                self._w,
                tr("Export Everything", "MainWindow"),
                message,
            )
            return
        self._w._toast(
            tr(
                "Exported settings, profiles, rules, and site defaults to {path}. Credentials have been stripped.",
                "MainWindow",
            ).format(path=Path(path).name),
            "success",
        )
        self._w.log(message)

    def _import_everything(self) -> None:
        from core.downloads.services import describe_payload, load_export_file

        path, _ = QFileDialog.getOpenFileName(
            self._w,
            tr("Import Everything", "MainWindow"),
            "",
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message, payload = load_export_file(path)
        if not ok or payload is None:
            QMessageBox.critical(
                self._w,
                tr("Import Everything", "MainWindow"),
                message,
            )
            return
        summary = describe_payload(payload)
        reply = QMessageBox.question(
            self._w,
            tr("Import Everything", "MainWindow"),
            tr(
                "The file at {name} contains:\n\n{summary}\n\n"
                "Importing will overwrite your current settings, "
                "profiles, rules, site defaults, and ignored URLs. "
                "Cookie profiles will be imported without file paths, "
                "so you'll need to re-point each one.\n\n"
                "Proceed?",
                "MainWindow",
            ).format(name=Path(path).name, summary=summary),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        failed = self._apply_export_payload(payload)
        if failed:
            self._w._toast(
                tr(
                    "Imported from {name}, but these parts could not be applied: {parts}. See the log for details.",
                    "MainWindow",
                ).format(
                    name=Path(path).name,
                    parts=", ".join(failed),
                ),
                "warning",
            )
            return
        self._w._toast(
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
            save_cookie_profiles,
            save_ignored_urls,
            save_url_rules,
            validate_settings,
        )

        failed: list = []
        # 1. Settings.
        try:
            current = self._w._current_settings_dict()
            merged = validate_settings(payload["settings"], base=current)
            self._w.settings = merged
            self._w._apply_window_level_settings(self._w.settings)
            self._w.log("Comprehensive import: settings applied.")
        except Exception as e:  # noqa: BLE001
            failed.append(tr("settings", "MainWindow"))
            self._w.log(f"Comprehensive import: settings failed: {e}")
        # 2. Download profiles.
        try:
            # BUG-50: merge by id instead of replacing the whole list, so
            # a file without this section (or with an empty one) can't wipe
            # the profiles you already have.
            from core.base import load_download_profiles as _load_profiles
            from core.downloads.services import merge_download_profiles

            if save_download_profiles(merge_download_profiles(_load_profiles(), payload.get("download_profiles"))):
                self._w._refresh_download_profile_combo()
                self._w.log("Comprehensive import: download profiles applied.")
            else:
                self._w.log("Comprehensive import: download profiles could not be saved.")
                failed.append(tr("download profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: download profiles failed: {e}")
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

            existing_profiles = {p["id"]: p for p in _load_cookie_profiles() if isinstance(p, dict) and p.get("id")}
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
                self._w.log("Comprehensive import: cookie profiles applied.")
            else:
                self._w.log("Comprehensive import: cookie profiles could not be saved.")
                failed.append(tr("cookie profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: cookie profiles failed: {e}")
            failed.append(tr("cookie profiles", "MainWindow"))
        # 4. URL rules.
        try:
            if save_url_rules(payload["url_rules"]):
                self._w._url_rules = load_url_rules()
                self._w._schedule_scan()
                self._w.log("Comprehensive import: URL rules applied.")
            else:
                failed.append(tr("URL rules", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: URL rules failed: {e}")
            failed.append(tr("URL rules", "MainWindow"))
        # 5. Site profiles.
        try:
            from core.base import save_site_profiles

            if save_site_profiles(payload["site_profiles"]):
                self._w.log("Comprehensive import: site profiles applied.")
            else:
                failed.append(tr("site profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: site profiles failed: {e}")
            failed.append(tr("site profiles", "MainWindow"))
        # 6. Ignored URLs.
        try:
            if save_ignored_urls(payload["ignored_urls"]):
                self._w._ignored_urls = set(load_ignored_urls())
                self._w.log("Comprehensive import: ignored URLs applied.")
            else:
                failed.append(tr("ignored URLs", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: ignored URLs failed: {e}")
            failed.append(tr("ignored URLs", "MainWindow"))
        # 7. Subscriptions and per-site rules.
        try:
            from core.subscriptions import save_subscriptions

            if payload.get("subscriptions") and not save_subscriptions(payload["subscriptions"]):
                failed.append(tr("subscriptions", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: subscriptions failed: {e}")
            failed.append(tr("subscriptions", "MainWindow"))
        try:
            from core.downloads.siterules import save_rules

            if payload.get("site_rules") and not save_rules(payload["site_rules"]):
                failed.append(tr("site rules", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: site rules failed: {e}")
            failed.append(tr("site rules", "MainWindow"))
        try:
            if payload.get("queue_settings"):
                manager = getattr(self._w, "_core_queue_manager", None)
                if manager is not None:
                    manager.set_queue_settings(payload["queue_settings"])
                else:
                    from core.base import save_queue_settings

                    save_queue_settings(payload["queue_settings"])
        except Exception as e:  # noqa: BLE001
            self._w.log(f"Comprehensive import: queues failed: {e}")
            failed.append(tr("queues", "MainWindow"))
        return failed
