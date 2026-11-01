"""
Simple download screen widgets (Part 5).

  SimpleFormatPicker  - resolution chips + container switch for one link.
                        Shows only what the link really offers.
  make_level_switch   - the Simple / Advanced switch for the Download page.

The picker holds no download logic. The page feeds it the selected link's
formats and writes its two signals back into the existing controls
(tab.quality_combo and options_panel.container_combo), so every other part of
the app keeps working unchanged.
"""

from typing import Optional, Sequence

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

import ui_kit
from core import format_choice as fc
from core.i18n import tr
from kit_widgets import ChipGroup, Segmented


def _tr(text: str) -> str:
    return tr(text, "MainWindow")


def make_level_switch(level: str = fc.DEFAULT_UI_LEVEL) -> Segmented:
    switch = Segmented([("simple", _tr("Simple")), ("advanced", _tr("Advanced"))],
                       value=fc.normalize_ui_level(level))
    switch.setAccessibleName(_tr("Interface level"))
    switch.setToolTip(_tr("Simple shows resolution and container only. Advanced shows everything."))
    return switch


class SimpleFormatPicker(ui_kit.Card):
    qualityChanged = Signal(str)     # "1080p" or "Best"
    containerChanged = Signal(str)   # "Auto" / "MP4" / "MKV" / "WebM"

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(False, parent)
        self._formats: list = []
        self._quality = "Best"
        self._container = "Auto"
        self._busy = False

        self.empty_label = QLabel(_tr("Add a link to choose its quality"))
        self.empty_label.setProperty("role", "muted")
        self.body.addWidget(self.empty_label)

        self.content = QWidget()
        col = QVBoxLayout(self.content)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        self.quality_title = QLabel(_tr("Resolution"))
        self.quality_title.setProperty("role", "subtitle")
        col.addWidget(self.quality_title)
        self.chips = ChipGroup(exclusive=True)
        self.chips.valueChanged.connect(self._on_chip)
        col.addWidget(self.chips)

        self.container_title = QLabel(_tr("Container"))
        self.container_title.setProperty("role", "subtitle")
        col.addWidget(self.container_title)
        self.container_switch = Segmented([(c, c) for c in fc.CONTAINERS], value="Auto")
        self.container_switch.valueChanged.connect(self._on_container)
        col.addWidget(self.container_switch)

        self.note = QLabel("")
        self.note.setProperty("role", "muted")
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        self.body.addWidget(self.content)
        self.content.setVisible(False)

    # -- public ---------------------------------------------------------------------

    def clear(self) -> None:
        self._formats = []
        self.content.setVisible(False)
        self.empty_label.setVisible(True)
        self.empty_label.setText(_tr("Add a link to choose its quality"))

    def set_unavailable(self, text: str) -> None:
        """Audio-only downloads, custom selectors, playlists: explain instead of offering chips."""
        self._formats = []
        self.content.setVisible(False)
        self.empty_label.setText(text)
        self.empty_label.setVisible(True)

    def set_state(self, formats: Optional[Sequence[dict]], quality: str = "Best",
                  container: str = "Auto") -> None:
        self._formats = list(formats or [])
        heights = fc.available_heights(self._formats)
        if not heights:
            self.set_unavailable(_tr("This link does not offer a choice of resolution."))
            return
        self._busy = True
        try:
            current = fc.parse_height(quality)
            if current is not None and current not in heights:
                current = next((h for h in heights if h <= current), heights[-1])
            self._quality = fc.height_label(current) if current else "Best"
            self.chips.clear()
            self._add_chip("Best", _tr("Best"), self._size_caption(None))
            for h in heights:
                caption = fc.height_caption(h)
                size = self._size_caption(h)
                self.chips.addChip(fc.height_label(h), fc.height_label(h),
                                   " · ".join(x for x in (caption, size) if x))
            self.chips.setValue(self._quality)
            self._container = container if container in fc.CONTAINERS else "Auto"
            self._refresh_containers()
        finally:
            self._busy = False
        self.empty_label.setVisible(False)
        self.content.setVisible(True)

    def quality(self) -> str:
        return self._quality

    def container(self) -> str:
        return self._container

    # -- internals ------------------------------------------------------------------

    def _add_chip(self, value: str, text: str, caption: str) -> None:
        self.chips.addChip(value, text, caption)

    def _size_caption(self, height: Optional[int]) -> str:
        try:
            return fc.size_text(fc.estimate_size(self._formats, height))
        except Exception:
            return ""

    def _refresh_containers(self) -> None:
        height = fc.parse_height(self._quality)
        choices = {c.value: c for c in fc.container_choices(self._formats, height)}
        for name, choice in choices.items():
            self.container_switch.setValueEnabled(name, choice.available)
        if not choices[self._container].available:
            self._container = "Auto"
        self.container_switch.setValue(self._container, emit=False)
        self.note.setText(choices[self._container].note)

    def _on_chip(self, value) -> None:
        if self._busy:
            return
        self._quality = str(value)
        before = self._container
        self._busy = True
        try:
            self._refresh_containers()
        finally:
            self._busy = False
        self.qualityChanged.emit(self._quality)
        if self._container != before:
            self.containerChanged.emit(self._container)

    def _on_container(self, value) -> None:
        if self._busy:
            return
        self._container = str(value)
        self.note.setText(next(
            (c.note for c in fc.container_choices(self._formats, fc.parse_height(self._quality))
             if c.value == self._container), ""))
        self.containerChanged.emit(self._container)