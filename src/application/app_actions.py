"""Qt-free implementations of the File / Tools / Help menu actions (same behaviour as the widget window)."""
import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_MAX_URL_FILE_BYTES = 2 * 1024 * 1024

SHORTCUTS = [
    ("Ctrl+1 … Ctrl+5", "Switch to Download / Queue / History / Tools / Settings"),
    ("Ctrl+N", "Focus the link box"),
    ("Ctrl+O", "Import links from a file"),
    ("Ctrl+S", "Export the links in the box"),
    ("Ctrl+D", "Analyze the links in the box"),
    ("Ctrl+F", "Focus the current page's filter / search box"),
    ("Ctrl+K", "Command palette"),
    ("Ctrl+Q", "Quit"),
    ("F1", "Show this list"),
    ("F5", "Check dependencies"),
    ("Escape", "Clear the current page's filter, then its selection"),
    ("Delete (Queue)", "Remove selected from the queue (undo-able)"),
    ("Ctrl+Up / Ctrl+Down (Queue)", "Move selected up / down"),
    ("Space (Queue)", "Pause / resume selected"),
]


class AppActions:
    def __init__(self, queue_service=None, settings_service=None):
        self.queue = queue_service
        self.settings = settings_service

    # ---- helpers ------------------------------------------------------------------------------------
    def _settings_dict(self) -> Dict[str, Any]:
        return dict(self.settings.settings) if self.settings is not None else {}

    def _items(self) -> Dict[str, Dict]:
        return self.queue.manager.queue_items if self.queue is not None else {}

    def folder(self) -> str:
        return str(self._settings_dict().get("folder") or (self.queue.default_folder if self.queue else "") or "")

    # ---- links --------------------------------------------------------------------------------------
    def import_urls(self, path: str) -> Tuple[List[str], int, str]:
        """(accepted urls, filtered-by-rules count, error)."""
        from core import persistence, url_ops
        try:
            with open(path, "rb") as handle:
                text = handle.read(_MAX_URL_FILE_BYTES).decode("utf-8-sig", errors="ignore")
        except OSError as exc:
            return [], 0, f"Import failed: {exc.strerror or exc}"
        urls = url_ops.extract_url_candidates(text)
        rules = persistence.load_url_rules()
        accepted = [u for u in urls if url_ops.url_allowed(u, rules)]
        return accepted, len(urls) - len(accepted), ""

    @staticmethod
    def export_text(path: str, text: str) -> str:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        except OSError as exc:
            return f"Export failed: {exc.strerror or exc}"
        return ""

    # ---- queue report ---------------------------------------------------------------------------------
    def queue_report(self, path: str, fmt: str) -> str:
        from core.queue_report import generate_report
        try:
            content = generate_report(self._items(), fmt)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
        except (ValueError, OSError) as exc:
            return str(exc)
        return ""

    # ---- job files ------------------------------------------------------------------------------------
    def export_job_file(self, path: str, urls: List[str], panel: Dict[str, Any]) -> Tuple[bool, str]:
        from core.job_files import export_job_file
        return export_job_file(path, urls, {"panel": panel, "folder": self.folder()})

    @staticmethod
    def import_job_file(path: str):
        from core.job_files import import_job_file
        return import_job_file(path)

    # ---- export / import everything --------------------------------------------------------------------
    def export_everything(self, path: str) -> Tuple[bool, str]:
        from core.comprehensive_export import export_all
        return export_all(self._settings_dict(), path)

    @staticmethod
    def load_everything(path: str):
        from core.comprehensive_export import describe_payload, load_export_file
        ok, message, payload = load_export_file(path)
        return ok, message, payload, (describe_payload(payload) if ok and payload else "")

    def apply_everything(self, payload: Dict[str, Any]) -> List[str]:
        """Each section is applied on its own; returns the names of the sections that failed."""
        from core.comprehensive_export import merge_download_profiles
        from core import persistence as p
        failed: List[str] = []
        try:
            merged = p.validate_settings(payload["settings"], base=self._settings_dict())
            if self.settings is not None:
                for key, value in merged.items():
                    self.settings.set_raw(key, value)
        except Exception:  # noqa: BLE001
            failed.append("settings")
        try:
            if not p.save_download_profiles(merge_download_profiles(p.load_download_profiles(),
                                                                    payload.get("download_profiles"))):
                failed.append("download profiles")
        except Exception:  # noqa: BLE001
            failed.append("download profiles")
        try:
            existing = {x["id"]: x for x in p.load_cookie_profiles() if isinstance(x, dict) and x.get("id")}
            out = []
            for incoming in payload["cookie_profiles"]:
                if not isinstance(incoming, dict):
                    continue
                entry = dict(incoming)
                prior = existing.get(entry.get("id"))
                if prior and prior.get("file_path"):
                    entry["file_path"] = prior["file_path"]
                out.append(entry)
            if not p.save_cookie_profiles(out):
                failed.append("cookie profiles")
        except Exception:  # noqa: BLE001
            failed.append("cookie profiles")
        for name, saver, key in (("URL rules", p.save_url_rules, "url_rules"),
                                 ("ignored URLs", p.save_ignored_urls, "ignored_urls")):
            try:
                if not saver(payload[key]):
                    failed.append(name)
            except Exception:  # noqa: BLE001
                failed.append(name)
        try:
            from core.site_profiles import save_site_profiles
            if not save_site_profiles(payload["site_profiles"]):
                failed.append("site profiles")
        except Exception:  # noqa: BLE001
            failed.append("site profiles")
        return failed

    # ---- diagnostics ----------------------------------------------------------------------------------
    def diagnostics_preview(self) -> str:
        from core.diagnostics_bundle import describe_bundle_contents
        return describe_bundle_contents(self._settings_dict(), self._items())

    def export_diagnostics(self, path: str) -> Tuple[bool, str]:
        from core.diagnostics_bundle import create_bundle
        return create_bundle(path, self._settings_dict(), self._items())

    @staticmethod
    def default_diagnostics_name() -> str:
        return f"mdu-diagnostics-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"

    # ---- partial files --------------------------------------------------------------------------------
    def find_partials(self) -> Tuple[List[str], str]:
        """(orphaned partial files, error)."""
        folder = self.folder().strip()
        if not folder:
            return [], "Set a download folder first."
        if not Path(folder).is_dir():
            return [], f"The download folder doesn't exist:\n{folder}"
        return list(self.queue.manager.find_orphaned_partials(folder)), ""

    def delete_partials(self, files: List[str]) -> Tuple[int, List[str]]:
        deleted, errors = self.queue.manager.delete_orphaned_partials(files)
        return deleted, list(errors or [])

    # ---- dependencies / updates -----------------------------------------------------------------------
    def dependency_check(self) -> List[Dict[str, Any]]:
        from core.utils import run_dependency_checks
        return run_dependency_checks(self.folder() or str(Path.home() / "Downloads"))

    @staticmethod
    def summarize_dependencies(results: List[Dict[str, Any]]) -> str:
        from core.utils import summarize_dependency_results
        return summarize_dependency_results(results)

    def app_update(self, silent: bool = False) -> Dict[str, Any]:
        from core.constants import __version__
        from core.utils import app_update_repo_configured, check_app_update
        if not app_update_repo_configured():
            return {"status": "not_configured", "current": __version__}
        res = check_app_update(__version__, str(self._settings_dict().get("app_update_channel", "Stable")),
                               proxy=str(self._settings_dict().get("proxy", "") or ""))
        out = dict(res) if isinstance(res, dict) else {"status": "error"}
        out["current"] = __version__
        return out

    def ytdlp_update(self) -> Dict[str, Any]:
        """Compare the installed yt-dlp with the newest release on PyPI."""
        import json
        from core.utils import build_proxy_opener, parse_version
        try:
            import yt_dlp.version as v
            current = v.__version__
        except Exception:  # noqa: BLE001
            current = ""
        try:
            opener = build_proxy_opener(str(self._settings_dict().get("proxy", "") or ""))
            with opener.open("https://pypi.org/pypi/yt-dlp/json", timeout=10) as resp:
                latest = json.loads(resp.read().decode("utf-8"))["info"]["version"]
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "current": current, "error": str(exc)}
        newer = bool(current) and parse_version(latest) > parse_version(current)
        return {"status": "update_available" if newer else "up_to_date", "current": current, "latest": latest}

    # ---- help -----------------------------------------------------------------------------------------
    @staticmethod
    def about_text() -> str:
        from core.constants import APP_NAME, __version__
        return (f"{APP_NAME} {__version__}\n\nA comprehensive yt-dlp GUI with:\n- Advanced format selection\n"
                "- Playlist handling\n- Download history\n- Crash recovery\n- Speed limiting\n- Error categorization\n\n"
                "Built with Python and PySide6/Qt.\n\nDistributed under the MIT license.\n"
                "Powered by yt-dlp (https://github.com/yt-dlp/yt-dlp).")

    @staticmethod
    def shortcuts() -> List[Dict[str, str]]:
        return [{"keys": k, "what": w} for k, w in SHORTCUTS]
