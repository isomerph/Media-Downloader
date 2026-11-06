"""
One tab in the per-URL QTabWidget: shows the link-check result, lets
the user pick resolution/format (or audio quality), shows an estimated
file size, and (for playlists) whether to expand it and which range of
entries to queue.

Mirrors the Tk app's per-tab `state` dict (_add_video_tab et al.) as a
real widget class instead of a loose dict of Tk variables/widgets.

Phase 3 note: this widget is no longer shown inline on the Download
page - the visible surface is a LinkCard. The VideoTabWidget itself is
kept as the per-URL state holder (check_result, quality_combo selection,
fps/vcodec/acodec values, preset_format_selector, etc.) that main.py and
FormatDialog read from and write to. It is instantiated with no parent
and never added to a layout, so its own widgets stay hidden but fully
functional.
"""

from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QTextEdit,
    QLineEdit, QPushButton,
)

from core.utils import (
    audio_label, format_count, format_duration, format_size, format_upload_date,
    build_audio_format_map, build_video_format_map, estimate_video_size,
    pick_quality_for_target, available_fps_values, available_vcodec_labels,
    available_acodec_labels, categorize_error,
)
from core.error_display import translated_error_text
from core.i18n import tr


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


class VideoTabWidget(QWidget):
    # Emitted whenever the user changes the quality/format selection,
    # so the owner can refresh the size estimate (mirrors the old
    # quality_combo <<ComboboxSelected>> binding).
    quality_selected = Signal()

    def __init__(self, url: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.url = url
        self.label_prefix = "Video"
        self.check_result: Optional[dict] = None
        self.video_format_map: dict = {}
        self.audio_format_map: dict = {}
        self.preset_format_selector: Optional[str] = None
        self.video_bitrate_limit: Optional[int] = None
        # Logical (not rendered) state: True iff the Simple-mode FPS/codec
        # filter row should contribute to the format selector. Tracked
        # explicitly because isVisible() is False for any widget that
        # isn't on screen - and as of Phase 3, the row is never shown
        # inline at all, so it must be tracked as pure state.
        self._filters_active: bool = False

        layout = QVBoxLayout(self)

        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)
        self.info_text.setFixedHeight(150)
        layout.addWidget(self.info_text)

        controls = QHBoxLayout()
        self.quality_label = QLabel(tr("Quality:", "VideoTab"))
        controls.addWidget(self.quality_label)
        self.quality_combo = QComboBox()
        self.quality_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        controls.addWidget(self.quality_combo, 1)
        layout.addLayout(controls)

        # Friendly Simple-mode filters (FPS/video-codec/audio-codec).
        # Phase 3: this row is NOT shown inline anymore (FormatDialog is
        # the one place to set these); the combos are still populated so
        # FormatDialog's own copies have the current video's available
        # values to offer, and friendly_filters() still reads them so a
        # value set via FormatDialog still reaches the yt-dlp selector.
        filter_row = QHBoxLayout()
        self.fps_label = QLabel(tr("FPS:", "VideoTab"))
        filter_row.addWidget(self.fps_label)
        self.fps_combo = QComboBox()
        self.fps_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        filter_row.addWidget(self.fps_combo)
        self.vcodec_label = QLabel(tr("Video codec:", "VideoTab"))
        filter_row.addWidget(self.vcodec_label)
        self.vcodec_combo = QComboBox()
        self.vcodec_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        filter_row.addWidget(self.vcodec_combo)
        self.acodec_label = QLabel(tr("Audio codec:", "VideoTab"))
        filter_row.addWidget(self.acodec_label)
        self.acodec_combo = QComboBox()
        self.acodec_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        filter_row.addWidget(self.acodec_combo)
        filter_row.addStretch(1)
        self.filter_row_widget = QWidget()
        self.filter_row_widget.setLayout(filter_row)
        self.filter_row_widget.setVisible(False)
        layout.addWidget(self.filter_row_widget)

        self.size_label = _muted(tr("Estimated size: -", "VideoTab"))
        layout.addWidget(self.size_label)

        # Advanced-mode power-user row: a real Format Explorer and a
        # free-text yt-dlp format selector. Both write into the same
        # self.preset_format_selector a Quick Preset already uses
        # (apply_preset_format_selector), so main.py's enqueue code
        # needs no changes to support either. Hidden now that this
        # widget has no visible surface, but kept for state round-trip.
        advanced_row = QHBoxLayout()
        self.explore_formats_btn = QPushButton(tr("Explore Formats...", "VideoTab"))
        self.explore_formats_btn.setVisible(False)
        self.explore_formats_btn.clicked.connect(self._open_format_explorer)
        advanced_row.addWidget(self.explore_formats_btn)
        self.custom_selector_label = QLabel(tr("Custom selector:", "VideoTab"))
        self.custom_selector_label.setVisible(False)
        advanced_row.addWidget(self.custom_selector_label)
        self.custom_selector_edit = QLineEdit()
        self.custom_selector_edit.setPlaceholderText(tr("e.g. bestvideo+bestaudio/best", "VideoTab"))
        self.custom_selector_edit.setToolTip(tr(
            "A raw yt-dlp format selector, applied instead of everything else above. "
            "Leave blank to go back to the normal quality controls.", "VideoTab",
        ))
        self.custom_selector_edit.setVisible(False)
        self.custom_selector_edit.editingFinished.connect(self._on_custom_selector_edited)
        advanced_row.addWidget(self.custom_selector_edit, 1)
        self.advanced_row_widget = QWidget()
        self.advanced_row_widget.setLayout(advanced_row)
        self.advanced_row_widget.setVisible(False)
        layout.addWidget(self.advanced_row_widget)

        self.playlist_scope_label = _muted("")
        self.playlist_scope_label.setVisible(False)
        layout.addWidget(self.playlist_scope_label)

        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Check lifecycle
    # ------------------------------------------------------------------

    def set_checking(self) -> None:
        self.info_text.setPlainText("Checking link...")

    def set_result(self, result: dict) -> None:
        self.check_result = result
        if not result.get("valid"):
            error_message = result.get("error", "")
            title, suggestion = translated_error_text(categorize_error(error_message))
            self.info_text.setPlainText(
                f"{tr('Could not read this link', 'VideoTab')}\n\n"
                f"{title}\n{suggestion}\n\n"
                f"{tr('Details:', 'VideoTab')}\n{error_message}"
            )
            self.playlist_scope_label.setVisible(False)
            return

        # Every key accessed below is always present on a real
        # check_link_status result. `.get()` defaults keep a partial
        # result (tests, a hand-built dict, a check that aborts before
        # the sample extract) from crashing the entire Download page,
        # and render identically for real results because the keys
        # exist with real values in that path.
        info = result.get("info") or {}
        lines = []
        lines.append(f"Type: {result.get('url_type', 'video')}")
        if result.get("is_playlist"):
            lines.append(f"Playlist: {info.get('title', 'Unknown')}")
            lines.append(f"Uploader: {info.get('uploader', 'Unknown')}")
            lines.append(f"Playlist ID: {result.get('playlist_id') or 'Unknown'}")
            lines.append(f"Website: {result.get('website') or 'Unknown'}")
            lines.append(f"Videos in playlist: {result.get('playlist_count', 0)}")
            if result.get("total_duration"):
                lines.append(f"Total duration: {format_duration(result['total_duration'])}")
            if result.get("first_titles"):
                lines.append("First videos:")
                for title in result["first_titles"]:
                    lines.append(f"  \u2022 {title}")
            self.playlist_scope_label.setText(tr(
                "Choose the selected video, a range, or the entire playlist when you add it to Queue.",
                "VideoTab",
            ))
            self.playlist_scope_label.setVisible(True)
        else:
            lines.append(f"Title: {info.get('title', 'Unknown')}")
            lines.append(f"Uploader: {info.get('uploader', 'Unknown')}")
            lines.append(f"Duration: {info.get('duration_string') or format_duration(info.get('duration'))}")
            lines.append(f"Views: {format_count(info.get('view_count'))}")
            # M-follow-up: `check_link_status` always sets these keys,
            # but a synthetic result dict (tests, a future caller that
            # builds a result by hand, a check that aborts before the
            # sample extract) doesn't have to. Direct `[...]` access
            # here used to crash the entire Download page on a minimal
            # dict; `.get()` degrades gracefully - format_count(None)
            # and format_upload_date(None) both return "Unknown", so
            # the display is identical for real results.
            lines.append(f"Likes: {format_count(result.get('like_count'))}")
            lines.append(f"Upload date: {format_upload_date(result.get('upload_date'))}")
            lines.append(f"Video ID: {result.get('video_id') or 'Unknown'}")
            lines.append(f"Website: {result.get('website') or 'Unknown'}")
            # Item 18: hint the chapter count if present so the user
            # knows to look at the Chapters tab in Link Info.
            _chapters = info.get("chapters") or []
            if _chapters:
                lines.append(f"Chapters: {len(_chapters)}")
            self.playlist_scope_label.setVisible(False)

        if result.get("resolutions"):
            lines.append(f"Available resolutions: {', '.join(f'{r}p' for r in result['resolutions'])}")
        if result.get("audio_formats"):
            lines.append(
                "Available audio qualities: "
                + ", ".join(audio_label(f) for f in result["audio_formats"])
            )

        self.info_text.setPlainText("\n".join(lines))

    def relabel(self, tab_widget, index: int) -> None:
        """Update this tab's label in the owning QTabWidget to
        "Video N" or "Video N: <short title>" once a title is known."""
        self.label_prefix = f"Video {index}"
        suffix = ""
        if self.check_result and self.check_result.get("valid"):
            title = (self.check_result.get("info") or {}).get("title") or ""
            if title:
                suffix = f": {title[:18]}" + ("..." if len(title) > 18 else "")
        idx = tab_widget.indexOf(self)
        if idx != -1:
            tab_widget.setTabText(idx, f"{self.label_prefix}{suffix}")

    # ------------------------------------------------------------------
    # Quality options
    # ------------------------------------------------------------------

    def has_friendly_filters(self) -> bool:
        """True when the FPS/codec combos hold this video's format data.

        Phase 3: used by FormatDialog to decide whether to show its own
        copies of those controls. Independent of the inline row's
        visibility - that row is now never shown (FormatDialog is the
        one place to set them), but the combos are still populated so
        the dialog has values to display."""
        return self._filters_active

    def refresh_quality_options(self, media_type: str, advanced_formats: bool, preferred_quality: str) -> None:
        if not self.check_result or not self.check_result.get("valid"):
            return
        result = self.check_result
        combo = self.quality_combo
        current = combo.currentText()

        # Phase 3: the advanced row is not shown inline either - it's the
        # state holder for preset_format_selector / custom_selector_edit,
        # which FormatDialog and the Format Explorer write to.
        self.advanced_row_widget.setVisible(False)

        # Whether the FPS/codec combos should contribute to the format
        # selector, and whether FormatDialog should show its own copies.
        # This is a logical flag, not a visibility flag, so it stays
        # meaningful even though the row itself is never painted.
        show_filters = media_type == "video" and not advanced_formats
        self._filters_active = show_filters
        self.filter_row_widget.setVisible(False)
        if show_filters:
            self._populate_friendly_filters(result.get("formats") or [])

        combo.blockSignals(True)
        try:
            if media_type == "video":
                if advanced_formats:
                    self.quality_label.setText(tr("Format:", "VideoTab"))
                    self.video_format_map = build_video_format_map(result.get("formats") or [])
                    values = list(self.video_format_map.keys()) or ["Best"]
                    combo.clear()
                    combo.addItems(values)
                    if current not in values:
                        combo.setCurrentIndex(0)
                    else:
                        combo.setCurrentText(current)
                else:
                    self.quality_label.setText(tr("Resolution:", "VideoTab"))
                    values = ["Best"] + [
                        f"{r}p" for r in (result.get("resolutions") or [])
                    ]
                    combo.clear()
                    combo.addItems(values)
                    if current not in values:
                        combo.setCurrentText(pick_quality_for_target(values, preferred_quality))
                    else:
                        combo.setCurrentText(current)
                    self.video_format_map = {}
                self.audio_format_map = {}
            else:
                self.quality_label.setText(tr("Audio quality:", "VideoTab"))
                self.audio_format_map = build_audio_format_map(
                    result.get("audio_formats") or []
                )
                self.video_format_map = {}
                values = list(self.audio_format_map.keys()) or ["Best available"]
                combo.clear()
                combo.addItems(values)
                if current not in values:
                    combo.setCurrentIndex(0)
                else:
                    combo.setCurrentText(current)
        finally:
            combo.blockSignals(False)

        self.update_size_estimate(media_type, advanced_formats)

    def apply_preferred_quality(self, media_type: str, advanced_formats: bool, target: str) -> bool:
        """Returns True if applied (mirrors the "applied N videos" count
        the old _apply_preferred_quality_to_all logged)."""
        if advanced_formats or media_type != "video":
            return False
        if not self.check_result or not self.check_result.get("valid"):
            return False
        values = ["Best"] + [
            f"{r}p" for r in (self.check_result.get("resolutions") or [])
        ]
        self.quality_combo.blockSignals(True)
        self.quality_combo.setCurrentText(pick_quality_for_target(values, target))
        self.quality_combo.blockSignals(False)
        self.update_size_estimate(media_type, advanced_formats)
        return True

    def apply_preset_format_selector(self, selector: Optional[str]) -> bool:
        """Store a raw format-selector override for this tab (from a
        Quick Preset, the Format Explorer, or the custom-selector box),
        used in place of whatever the dropdown says when options are
        built for the queue. Returns True if this tab had a valid check
        result to apply to."""
        self._sync_custom_selector_text(selector)
        if not self.check_result or not self.check_result.get("valid"):
            self.preset_format_selector = selector  # applies once the check finishes
            return False
        self.preset_format_selector = selector
        return True

    def _sync_custom_selector_text(self, selector: Optional[str]) -> None:
        """Keeps the visible text box in sync when preset_format_selector
        is set some other way (a Quick Preset, the Format Explorer) -
        otherwise picking a preset from the menu would silently leave
        the text box showing something stale or blank while a different
        selector is actually active underneath it."""
        self.custom_selector_edit.blockSignals(True)
        self.custom_selector_edit.setText(selector or "")
        self.custom_selector_edit.blockSignals(False)

    def _on_custom_selector_edited(self) -> None:
        text = self.custom_selector_edit.text().strip()
        self.preset_format_selector = text or None

    def _populate_friendly_filters(self, formats: list) -> None:
        """Fills the FPS/video-codec/audio-codec combos with only the
        values actually present in this video's formats (plus "Any"),
        preserving each combo's current selection if it's still valid
        after a re-check (e.g. the person re-analyzed the same URL)."""
        any_label = tr("Any", "VideoTab")
        for combo, values in (
            (self.fps_combo, [str(v) for v in available_fps_values(formats)]),
            (self.vcodec_combo, available_vcodec_labels(formats)),
            (self.acodec_combo, available_acodec_labels(formats)),
        ):
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(any_label)
            combo.addItems(values)
            combo.setCurrentText(current if current in values else any_label)
            combo.blockSignals(False)

    def friendly_filters(self) -> tuple:
        """(fps, vcodec_label, acodec_label) from the friendly filter
        combos, each None when left at "Any" - fed into
        utils.video_format_selector() to build the actual yt-dlp format
        string. Returns all-None when the row isn't active for this tab
        (audio downloads, or Advanced mode active) so a stale filter
        picked earlier in a different mode can't leak into the selector.

        Uses self._filters_active (logical state set by
        refresh_quality_options) rather than isVisible(), because
        isVisible() is False now that the row is never shown inline -
        which would silently drop every FPS/codec filter set via
        FormatDialog."""
        if not self._filters_active:
            return None, None, None
        any_label = tr("Any", "VideoTab")

        def value(combo: QComboBox):
            text = combo.currentText()
            return None if text == any_label or not text else text

        fps_text = value(self.fps_combo)
        return (int(fps_text) if fps_text else None), value(self.vcodec_combo), value(self.acodec_combo)

    def _open_format_explorer(self) -> None:
        if not self.check_result or not self.check_result.get("valid"):
            return
        from dialogs import FormatExplorerDialog
        dlg = FormatExplorerDialog(self.check_result.get("formats") or [], self)
        if dlg.exec() and dlg.chosen_selector():
            self.apply_preset_format_selector(dlg.chosen_selector())

    def estimate_size_bytes(self, media_type: str, advanced_formats: bool) -> Optional[int]:
        """Raw byte estimate matching what update_size_estimate renders.

        Single source of truth for the estimate: the size label and the
        queue item's estimated_size_bytes (used by the queue-wide
        "N GB left" total) both read from here. Before this, the
        branch logic was written twice and could drift apart - a change
        to one call site would have made the label disagree with the
        queue figure."""
        if not self.check_result or not self.check_result.get("valid"):
            return None
        result = self.check_result
        formats = result.get("formats") or []

        if media_type == "video":
            if advanced_formats and self.video_format_map:
                info = self.video_format_map.get(self.quality_combo.currentText())
                if info is None:
                    return None
                size = info.get("filesize") or 0
                if info.get("needs_audio"):
                    best_audio = max(
                        (f.get("filesize") or f.get("filesize_approx") or 0
                         for f in result.get("audio_formats") or []),
                        default=0,
                    )
                    size += best_audio
                return size or None
            return estimate_video_size(formats, self.quality_combo.currentText())

        fmt_id = self.audio_format_map.get(self.quality_combo.currentText())
        chosen = next(
            (f for f in (result.get("audio_formats") or [])
             if f.get("format_id") == fmt_id),
            None,
        )
        return (chosen.get("filesize") or chosen.get("filesize_approx")) if chosen else None

    def update_size_estimate(self, media_type: str, advanced_formats: bool) -> None:
        """Render the byte estimate returned by estimate_size_bytes
        into size_label. Kept as a separate method because it's called
        on every combo change and has no useful return value - the
        enqueue paths call estimate_size_bytes directly."""
        if not self.check_result or not self.check_result.get("valid"):
            return
        size = self.estimate_size_bytes(media_type, advanced_formats)
        self.size_label.setText(f"Estimated size: {format_size(size)}")