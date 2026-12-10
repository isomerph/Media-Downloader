"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.dropzone; this mixin forwards to it."""

from ui.window.controllers.dropzone import DropZoneController


class DropZoneMixin:
    @property
    def _dropzone(self):
        ctrl = self.__dict__.get("__dropzone_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__dropzone_ctrl"] = DropZoneController(self)
        return ctrl

    def _ensure_drop_zone(self):
        return self._dropzone._ensure_drop_zone()

    def _remember_drop_zone_pos(self, pos):
        return self._dropzone._remember_drop_zone_pos(pos)

    def _on_drop_zone_toggled(self, checked):
        return self._dropzone._on_drop_zone_toggled(checked)

    def _toggle_drop_zone(self):
        return self._dropzone._toggle_drop_zone()

    def _on_drop_zone_items(self, items):
        return self._dropzone._on_drop_zone_items(items)

    def _drop_zone_download(self):
        return self._dropzone._drop_zone_download()

    def _on_tray_activated_open(self):
        return self._dropzone._on_tray_activated_open()
