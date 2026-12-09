"""The drop zone: creating it, keeping it in step with a setting, and handing what it receives to the window."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from core.base import tr
from ui.system.drop_zone import DropZone, visible_position


class DropZoneController:
    """Moved out of the window mixin of the same name; the window forwards to it."""

    def __init__(self, window):
        self._w = window

    def _ensure_drop_zone(self) -> DropZone:
        zone = getattr(self._w, "_drop_zone", None)
        if zone is None:
            zone = DropZone()
            zone.items_dropped.connect(self._w._on_drop_zone_items)
            zone.download_requested.connect(self._w._drop_zone_download)
            zone.open_requested.connect(self._w._on_tray_activated_open)
            zone.moved.connect(lambda pos: self._w._remember_drop_zone_pos(pos))
            zone.hidden_by_user.connect(lambda: self._w.drop_zone_check.setChecked(False))
            app = QApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(zone.close)
            self._w._drop_zone = zone
            pos = visible_position(self._w.settings.get("drop_zone_pos"))
            if pos is None:
                screen = QApplication.primaryScreen()
                if screen is not None:
                    area = screen.availableGeometry()
                    zone.move(area.right() - zone.width() - 24, area.bottom() - zone.height() - 24)
            else:
                zone.move(pos)
        return zone

    def _remember_drop_zone_pos(self, pos) -> None:
        self._w.settings["drop_zone_pos"] = [int(pos.x()), int(pos.y())]

    def _on_drop_zone_toggled(self, checked: bool) -> None:
        zone = self._w._ensure_drop_zone() if checked else getattr(self._w, "_drop_zone", None)
        if zone is None:
            return
        if checked:
            zone.show()
            zone.raise_()
        else:
            zone.hide()

    def _toggle_drop_zone(self) -> None:
        self._w.drop_zone_check.setChecked(not self._w.drop_zone_check.isChecked())

    def _on_drop_zone_items(self, items: list) -> None:
        """Links, magnets and files dropped on the zone: add them without bringing the window forward."""
        before = len(self._w.url_text.toPlainText().splitlines())
        self._w._handle_cli_args(list(items), show_page=False)
        added = max(0, len(self._w.url_text.toPlainText().splitlines()) - before)
        magnets = sum(1 for item in items if item.lower().startswith("magnet:") or item.lower().endswith(".torrent"))
        total = added + magnets
        zone = getattr(self._w, "_drop_zone", None)
        if zone is not None:
            zone.note_added(total, "" if total else tr("Already added", "DropZone"))
        if total:
            self._w._toast(tr("Added {n} item(s) from the drop zone.", "MainWindow").format(n=total))

    def _drop_zone_download(self) -> None:
        """Start the links that were dropped (the same as pressing Download in the window)."""
        if not self._w.video_tabs:
            self._w._toast(tr("Nothing to download yet. Drop some links first.", "MainWindow"), "warning")
            return
        QTimer.singleShot(0, self._w._add_all_to_queue)

    def _on_tray_activated_open(self) -> None:
        self._w._restore_from_tray()
