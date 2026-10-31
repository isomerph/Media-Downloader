"""
FormatDialog: one focused place to set a video/audio's quality, FPS,
codec, container, and audio format/bitrate, plus the Format Explorer and
custom yt-dlp selector escape hatches - instead of all of that living
permanently in the main Download page.

Reads current state from a VideoTabWidget + OptionsPanel on open and
writes it back to them on Apply. It does NOT reparent any of their
existing widgets (too fragile across a modal dialog's lifecycle) -
it builds its own copies of the relevant combos, pre-filled with the
tab/panel's current values and options, so opening/closing this dialog
carries no risk to either one's own layout.

Phase 3: this is now the *only* surface for FPS/codec/container/
bitrate editing on the Download page - the tab itself no longer shows
those controls inline. See VideoTabWidget.has_friendly_filters() for
why the dialog checks a logical flag rather than widget visibility.
"""

from typing import Optional

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QComboBox,
    QPushButton, QLineEdit, QWidget, QMessageBox,
)

from core.constants import (
    CONTAINER_OPTIONS, AUDIO_FORMAT_OPTIONS, AUDIO_BITRATES,
    AUDIO_FORMATS_WITH_BITRATE,
)
from core.utils import available_video_bitrate_values
from core.i18n import tr


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


def format_summary_text(tab, options_panel) -> str:
    """One-line "1080p \u2022 H.264 \u2022 MP4" style summary for the
    Download page's Format card, matching whatever FormatDialog would
    show as the current state for this tab."""
    if tab is None or not (tab.check_result and tab.check_result.get("valid")):
        return tr("Add a link to choose its format", "FormatDialog")

    if tab.preset_format_selector:
        return tr("Custom selector: {selector}", "FormatDialog").format(selector=tab.preset_format_selector)

    media_type = options_panel.media_type()
    parts = [tab.quality_combo.currentText() or "Best"]
    if media_type == "video":
        fps, vcodec, acodec = tab.friendly_filters()
        if fps:
            parts.append(f"{fps} FPS")
        if vcodec:
            parts.append(vcodec)
        if tab.video_bitrate_limit:
            parts.append(tr("up to {bitrate} kb/s", "FormatDialog").format(bitrate=tab.video_bitrate_limit))
        container = options_panel.container()
        if container != "Auto":
            parts.append(container)
    else:
        audio_format = options_panel.audio_format()
        parts.append(audio_format)
        # M27.3: bitrate is only meaningful for lossy formats. FLAC
        # and WAV are lossless (no bitrate target), and Auto keeps
        # the source as-is (no conversion). Showing "FLAC • 192 kbps"
        # or "Auto • 192 kbps" is misleading — 192 kbps is a target
        # for re-encoding, and neither of these re-encodes.
        if audio_format in AUDIO_FORMATS_WITH_BITRATE:
            bitrate = options_panel.mp3_quality()
            if bitrate != "Auto":
                parts.append(bitrate)
    # Item 1: append the estimated size so the pre-download summary
    # answers "how big will this be?" without making the user open
    # the Format dialog or hover. The size label is kept in sync by
    # update_size_estimate on every selection change; "Estimated
    # size: Unknown" (no size info for this stream) simply omits the
    # size rather than showing a misleading placeholder.
    size_text = _estimated_size_text(tab)
    if size_text:
        parts.append(size_text)
    return " \u2022 ".join(parts)


def _estimated_size_text(tab) -> str:
    """Extract the size portion of a VideoTabWidget's size_label text.

    Returns "" when the estimate is "Unknown" (no filesize info) so
    callers can omit the size fragment entirely instead of printing
    "Estimated size: Unknown" in the middle of a summary line.
    """
    if tab is None:
        return ""
    label = getattr(tab, "size_label", None)
    if label is None:
        return ""
    text = label.text()
    if ":" not in text:
        return ""
    value = text.split(":", 1)[1].strip()
    if not value or value.lower() == "unknown":
        return ""
    return value


class FormatDialog(QDialog):
    def __init__(self, tab, options_panel, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.tab = tab
        self.options_panel = options_panel
        self.setWindowTitle(tr("Format", "FormatDialog"))
        self.resize(460, 380)

        layout = QVBoxLayout(self)

        if tab is None or not (tab.check_result and tab.check_result.get("valid")):
            layout.addWidget(_muted(tr("Check a link first to choose its format.", "FormatDialog")))
            btn_row = QHBoxLayout()
            btn_row.addStretch(1)
            close_btn = QPushButton(tr("Close", "FormatDialog"))
            close_btn.clicked.connect(self.reject)
            btn_row.addWidget(close_btn)
            layout.addLayout(btn_row)
            self.fps_combo = self.vcodec_combo = self.acodec_combo = None
            self.container_combo = None
            self.finished.connect(self.deleteLater)
            return

        media_type = options_panel.media_type()
        is_video = media_type == "video"

        form = QGridLayout()
        r = 0

        form.addWidget(QLabel(tr("Quality:", "FormatDialog") if is_video else tr("Audio quality:", "FormatDialog")), r, 0)
        self.quality_combo = QComboBox()
        self.quality_combo.addItems([tab.quality_combo.itemText(i) for i in range(tab.quality_combo.count())])
        self.quality_combo.setCurrentText(tab.quality_combo.currentText())
        form.addWidget(self.quality_combo, r, 1)
        r += 1

        self.fps_combo = self.vcodec_combo = self.acodec_combo = None
        self.video_bitrate_combo = None
        self.container_combo = None
        self.audio_format_combo = None
        self.bitrate_combo = None

        if is_video:
            # Phase 3: check the tab's *logical* filter state, not the
            # inline row's visibility - the row is never shown inline
            # anymore, but the combos still hold this video's available
            # FPS/codec values, which the dialog now surfaces as the
            # primary way to pick them.
            if tab.has_friendly_filters():
                for label_text, src_combo, attr in (
                    (tr("FPS:", "FormatDialog"), tab.fps_combo, "fps_combo"),
                    (tr("Video codec:", "FormatDialog"), tab.vcodec_combo, "vcodec_combo"),
                    (tr("Audio codec:", "FormatDialog"), tab.acodec_combo, "acodec_combo"),
                ):
                    form.addWidget(QLabel(label_text), r, 0)
                    combo = QComboBox()
                    combo.addItems([src_combo.itemText(i) for i in range(src_combo.count())])
                    combo.setCurrentText(src_combo.currentText())
                    form.addWidget(combo, r, 1)
                    setattr(self, attr, combo)
                    r += 1

            form.addWidget(QLabel(tr("Max video bitrate:", "FormatDialog")), r, 0)
            self.video_bitrate_combo = QComboBox()
            self.video_bitrate_combo.addItem(tr("Any", "FormatDialog"), None)
            for bitrate in available_video_bitrate_values(tab.check_result.get("formats") or []):
                self.video_bitrate_combo.addItem(f"{bitrate} kb/s", bitrate)
            index = self.video_bitrate_combo.findData(tab.video_bitrate_limit)
            self.video_bitrate_combo.setCurrentIndex(index if index >= 0 else 0)
            form.addWidget(self.video_bitrate_combo, r, 1)
            r += 1

            form.addWidget(QLabel(tr("Container:", "FormatDialog")), r, 0)
            self.container_combo = QComboBox()
            self.container_combo.addItems(CONTAINER_OPTIONS)
            self.container_combo.setCurrentText(options_panel.container())
            form.addWidget(self.container_combo, r, 1)
            r += 1
        else:
            form.addWidget(QLabel(tr("Save as:", "FormatDialog")), r, 0)
            self.audio_format_combo = QComboBox()
            for fmt in AUDIO_FORMAT_OPTIONS:
                self.audio_format_combo.addItem(
                    tr("Auto (keep original)", "FormatDialog") if fmt == "Auto" else fmt, fmt,
                )
            idx = self.audio_format_combo.findData(options_panel.audio_format())
            if idx >= 0:
                self.audio_format_combo.setCurrentIndex(idx)
            form.addWidget(self.audio_format_combo, r, 1)
            r += 1

            form.addWidget(QLabel(tr("Bitrate:", "FormatDialog")), r, 0)
            self.bitrate_combo = QComboBox()
            for bitrate in AUDIO_BITRATES:
                self.bitrate_combo.addItem(
                    tr("Auto (keep source quality)", "FormatDialog") if bitrate == "Auto" else bitrate, bitrate,
                )
            idx = self.bitrate_combo.findData(options_panel.mp3_quality())
            if idx >= 0:
                self.bitrate_combo.setCurrentIndex(idx)
            form.addWidget(self.bitrate_combo, r, 1)
            r += 1

        layout.addLayout(form)

        power_row = QHBoxLayout()
        explore_btn = QPushButton(tr("Explore Formats...", "FormatDialog"))
        explore_btn.clicked.connect(self._open_explorer)
        power_row.addWidget(explore_btn)
        power_row.addStretch(1)
        layout.addLayout(power_row)

        layout.addWidget(_muted(tr("Custom yt-dlp selector (advanced, overrides everything above):", "FormatDialog")))
        self.custom_selector_edit = QLineEdit(tab.preset_format_selector or "")
        self.custom_selector_edit.setPlaceholderText(tr("e.g. bestvideo+bestaudio/best", "FormatDialog"))
        layout.addWidget(self.custom_selector_edit)

        layout.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "FormatDialog"))
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        apply_btn = QPushButton(tr("Apply", "FormatDialog"))
        apply_btn.setProperty("variant", "accent")
        apply_btn.clicked.connect(self._apply_and_accept)
        btn_row.addWidget(apply_btn)
        layout.addLayout(btn_row)
        self.finished.connect(self.deleteLater)

    def _open_explorer(self) -> None:
        if not self.tab.check_result or not self.tab.check_result.get("valid"):
            return
        from dialogs import FormatExplorerDialog
        dlg = FormatExplorerDialog(self.tab.check_result.get("formats") or [], self)
        if dlg.exec() and dlg.chosen_selector():
            self.custom_selector_edit.setText(dlg.chosen_selector())

    def _apply_and_accept(self) -> None:
        """Apply the dialog's choices.

        Format per-link choices (quality, fps, codecs, bitrate limit,
        custom selector) are written to the tab and affect only this
        URL. Container and audio-format settings are global to the
        panel, so changing them here would silently change every
        *other* link's next download too - which is what the previous
        implementation did. We now record what the user picked, and if
        it differs from the panel's current value, ask before applying
        it globally. Declining keeps the panel value and the download
        uses that instead."""
        tab = self.tab

        tab.quality_combo.blockSignals(True)
        tab.quality_combo.setCurrentText(self.quality_combo.currentText())
        tab.quality_combo.blockSignals(False)

        if self.fps_combo is not None:
            for src, dst in (
                (self.fps_combo, tab.fps_combo),
                (self.vcodec_combo, tab.vcodec_combo),
                (self.acodec_combo, tab.acodec_combo),
            ):
                dst.blockSignals(True)
                dst.setCurrentText(src.currentText())
                dst.blockSignals(False)

        if self.video_bitrate_combo is not None:
            tab.video_bitrate_limit = self.video_bitrate_combo.currentData()

        # Container: only touch the panel if the pick actually differs,
        # and confirm first.
        if self.container_combo is not None:
            wanted_container = self.container_combo.currentText()
            if wanted_container != self.options_panel.container():
                self._confirm_global_change(
                    "Container",
                    self.options_panel.container(),
                    wanted_container,
                    lambda: self.options_panel.container_combo.setCurrentText(wanted_container),
                )

        if self.audio_format_combo is not None:
            data = self.audio_format_combo.currentData()
            current_data = self.options_panel.audio_format_combo.currentData()
            if data != current_data:
                self._confirm_global_change(
                    "Audio format",
                    str(current_data),
                    str(data),
                    lambda: self._set_audio_format_data(data),
                )

        if self.bitrate_combo is not None:
            data = self.bitrate_combo.currentData()
            current_data = self.options_panel.mp3_quality_combo.currentData()
            if data != current_data:
                self._confirm_global_change(
                    "Audio quality",
                    str(current_data),
                    str(data),
                    lambda: self._set_audio_bitrate_data(data),
                )

        selector_text = self.custom_selector_edit.text().strip()
        tab.apply_preset_format_selector(selector_text or None)

        tab.update_size_estimate(self.options_panel.media_type(), self.options_panel.advanced_formats())
        self.accept()

    def _set_audio_format_data(self, data) -> None:
        idx = self.options_panel.audio_format_combo.findData(data)
        if idx >= 0:
            self.options_panel.audio_format_combo.setCurrentIndex(idx)

    def _set_audio_bitrate_data(self, data) -> None:
        idx = self.options_panel.mp3_quality_combo.findData(data)
        if idx >= 0:
            self.options_panel.mp3_quality_combo.setCurrentIndex(idx)

    def _confirm_global_change(self, label: str, old: str, new: str,
                                apply_callable) -> None:
        """Ask whether a container / audio setting change should apply
        to all links or just be dropped. Applying writes to the shared
        OptionsPanel; declining leaves the previous global value in
        place, which means this link downloads with the old setting -
        the correct behaviour since the download-options builder reads
        from the panel, not the dialog."""
        reply = QMessageBox.question(
            self,
            tr("Apply to all downloads?", "FormatDialog"),
            tr(
                "{label} is a global setting, shared with every other "
                "link.\n\nChange it from \"{old}\" to \"{new}\" for all "
                "of them?",
                "FormatDialog",
            ).format(label=label, old=old, new=new),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply == QMessageBox.Yes:
            apply_callable()