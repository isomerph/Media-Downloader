"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.exports; this mixin forwards to it."""

from ui.window.controllers.exports import ExportsController


class ExportsMixin:
    @property
    def _exports(self):
        ctrl = self.__dict__.get("__exports_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__exports_ctrl"] = ExportsController(self)
        return ctrl

    def _export_urls(self):
        self._exports._export_urls()

    def _export_queue_report(self, fmt=""):
        self._exports._export_queue_report(fmt)

    def _export_job_file(self):
        self._exports._export_job_file()

    def _import_job_file(self):
        self._exports._import_job_file()

    def _export_everything(self):
        self._exports._export_everything()

    def _import_everything(self):
        self._exports._import_everything()

    def _apply_export_payload(self, payload):
        return self._exports._apply_export_payload(payload)
