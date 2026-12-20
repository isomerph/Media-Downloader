"""One detected-link card: thumbnail + title + meta line + a compact.

Split out of lists.py; everything here is still importable from lists."""

from PySide6.QtCore import QPropertyAnimation, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from core.base import (
    tr,
)
from core.utils import (
    categorize_error,
    fix_actions_for,
    format_count,
    format_duration,
    format_upload_date,
    translated_error_text,
)
from ui.queue_view.facade import FacadeProxy
from ui.toolkit import kit as motion
from ui.toolkit import kit as ui_kit
from ui.toolkit.kit import focus_sibling_card

# Former module names resolve through the facade at call time.
library_dialogs = FacadeProxy()


class LinkCard(QFrame):
    """One row in the link-cards list.

    Emits clicked(url) when the user clicks anywhere on the card, and
    change_format_requested(url) when they click the card's own "Change
    format" button. The two signals are deliberately distinct: Qt routes
    a click on a child button to the button, not the card, so the card's
    mouseReleaseEvent never fires for that case - no risk of the format
    button also selecting the card it was already on.
    """

    clicked = Signal(str)
    change_format_requested = Signal(str)
    more_info_requested = Signal(str)
    # (url, action id from core.utils) - a one-click fix for a failed check
    fix_requested = Signal(str, str)
    quick_download_requested = Signal(str)

    THUMB_WIDTH = 160
    THUMB_HEIGHT = 90

    def _device_pixel_ratio(self) -> float:
        """DPR the thumbnail should be rendered at.

        Reads the label's own devicePixelRatioF() rather than
        QApplication.primaryScreen()'s - on a multi-monitor setup
        where the card is on a 1x display, primaryScreen() might
        return 2x, and vice versa. The label knows which screen it's
        actually on. If the widget isn't yet parented (or has no
        screen), fall back to 1.0 and let Qt upscale - slightly soft
        rather than the wrong size.

        Extracted as a method (rather than inlined) so tests can
        monkey-patch it to force a specific DPR without needing a
        real 2x display."""
        try:
            dpr = float(self.thumbnail.devicePixelRatioF())
        except AttributeError:
            dpr = float(self.thumbnail.devicePixelRatio())
        return dpr if dpr > 0 else 1.0

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = url
        self.setProperty("card", True)
        self.setProperty("interactive", True)
        self.setProperty("selected", False)
        self.setFrameShape(QFrame.NoFrame)
        self.setCursor(Qt.PointingHandCursor)
        # StrongFocus so Tab lands on the card and a click also transfers
        # focus to it. This is what makes the QSS rule
        #   QFrame[card="true"][interactive="true"]:focus
        # actually fire - without it the card was mouse-only and the
        # focus ring never rendered, even though the rule existed.
        self.setFocusPolicy(Qt.StrongFocus)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(14)

        self.thumbnail = QLabel()
        self.thumbnail.setFixedSize(self.THUMB_WIDTH, self.THUMB_HEIGHT)
        self.thumbnail.setProperty("role", "linkThumb")
        self.thumbnail.setAlignment(Qt.AlignCenter)
        self._render_placeholder()
        layout.addWidget(self.thumbnail, 0, Qt.AlignVCenter)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(4)

        self.title_label = QLabel(tr("Checking link...", "LinkCard"))
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "title")
        self.title_label.setWordWrap(True)
        text_column.addWidget(self.title_label)

        self.meta_label = QLabel(url)
        self.meta_label.setTextFormat(Qt.PlainText)
        self.meta_label.setProperty("role", "muted")
        self.meta_label.setWordWrap(True)
        text_column.addWidget(self.meta_label)

        chips = QHBoxLayout()
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(6)
        self.type_label = QLabel("")  # what the link is: Video, Playlist or File
        self.type_label.setTextFormat(Qt.PlainText)
        self.type_label.setProperty("role", "chip")
        self.type_label.setVisible(False)
        chips.addWidget(self.type_label)
        self.format_label = QLabel("")
        self.format_label.setTextFormat(Qt.PlainText)
        self.format_label.setProperty("role", "chip")
        self.format_label.setVisible(False)
        chips.addWidget(self.format_label)
        chips.addStretch(1)
        text_column.addLayout(chips)

        # C3 (from PART 2): warning chip row. Always constructed, so
        # set_result(..., warnings=...) can just set text + visibility;
        # no lazy widget creation.
        self.warning_label = QLabel("")
        self.warning_label.setTextFormat(Qt.PlainText)
        self.warning_label.setProperty("role", "chip")
        self.warning_label.setWordWrap(True)
        self.warning_label.setVisible(False)
        text_column.addWidget(self.warning_label, 0, Qt.AlignLeft)

        text_column.addStretch(1)
        layout.addLayout(text_column, 1)

        self.fix_btn = QPushButton("")
        self.fix_btn.setVisible(False)
        self._fix_action = ""
        self.fix_btn.clicked.connect(lambda: self.fix_requested.emit(self.url, self._fix_action))
        layout.addWidget(self.fix_btn, 0, Qt.AlignVCenter)

        self.more_info_btn = QPushButton(tr("More info", "LinkCard"))
        self.more_info_btn.setProperty("variant", "text")
        self.more_info_btn.setVisible(False)
        self.more_info_btn.clicked.connect(lambda: self.more_info_requested.emit(self.url))
        layout.addWidget(self.more_info_btn, 0, Qt.AlignVCenter)

        self.change_btn = QPushButton(tr("Change format", "LinkCard"))
        self.change_btn.setProperty("variant", "text")
        self.change_btn.setVisible(False)
        self.change_btn.clicked.connect(lambda: self.change_format_requested.emit(self.url))
        layout.addWidget(self.change_btn, 0, Qt.AlignVCenter)

        # Queue just this link, leaving the rest of the batch on the page.
        self.quick_btn = QPushButton(tr("Download this", "LinkCard"))
        self.quick_btn.setProperty("variant", "tonal")
        self.quick_btn.setVisible(False)
        self.quick_btn.setToolTip(tr("Add only this link to the queue", "LinkCard"))
        self.quick_btn.clicked.connect(lambda: self.quick_download_requested.emit(self.url))
        layout.addWidget(self.quick_btn, 0, Qt.AlignVCenter)

        # Which links of a batch "Download selected" should queue.
        self.select_box = QCheckBox()
        self.select_box.setChecked(True)
        self.select_box.setVisible(False)
        self.select_box.setToolTip(tr("Include this link when you use Download selected", "LinkCard"))
        self.select_box.setAccessibleName(tr("Include this link", "LinkCard"))
        layout.addWidget(self.select_box, 0, Qt.AlignVCenter)

    # ------------------------------------------------------------------
    # State updates
    # ------------------------------------------------------------------

    def set_selected(self, selected: bool) -> None:
        """Re-polish after setting the property so QSS's
        [selected="true"] rule actually takes effect - setProperty alone
        doesn't trigger a stylesheet re-evaluation."""
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _start_pulse(self) -> None:
        """Gentle fade on the title while the link is being checked, so a
        slow check reads as "working" rather than frozen. Skipped under
        reduced motion."""
        if motion.reduced() or getattr(self, "_pulse", None) is not None:
            return
        from PySide6.QtWidgets import QGraphicsOpacityEffect

        effect = QGraphicsOpacityEffect(self.title_label)
        self.title_label.setGraphicsEffect(effect)
        pulse = QPropertyAnimation(effect, b"opacity", self)
        pulse.setDuration(1000)
        pulse.setStartValue(1.0)
        pulse.setKeyValueAt(0.5, 0.45)
        pulse.setEndValue(1.0)
        pulse.setLoopCount(-1)
        pulse.start()
        self._pulse = pulse

    def _stop_pulse(self) -> None:
        pulse = getattr(self, "_pulse", None)
        if pulse is None:
            return
        pulse.stop()
        self._pulse = None
        self.title_label.setGraphicsEffect(None)

    def set_checking(self) -> None:
        self._start_pulse()
        self.title_label.setText(tr("Checking link...", "LinkCard"))
        self.meta_label.setText(self.url)
        self.format_label.setVisible(False)
        self.type_label.setVisible(False)
        self.clear_warnings()
        self.change_btn.setVisible(False)
        self.more_info_btn.setVisible(False)
        self._set_fix(None)

    def _set_fix(self, action) -> None:
        """Show (or hide) the one-click fix button. ``action`` is an
        (id, English label) pair from core.utils, or None."""
        if action:
            self._fix_action = action[0]
            self.fix_btn.setText(tr(action[1], "LinkCard"))
            self.fix_btn.setVisible(True)
        else:
            self._fix_action = ""
            self.fix_btn.setVisible(False)

    def set_warnings(self, warnings: list) -> None:
        """Render or refresh the warning chip row (PART 2).

        Uses the self.warning_label created in __init__ - no lazy
        creation, no layout surgery. The label already sits in the
        text column immediately below the format chip, so this is
        purely a text-and-visibility update.
        """
        if not warnings:
            self.clear_warnings()
            return
        self.warning_label.setText("  ·  ".join(warnings))
        self.warning_label.setVisible(True)

    def clear_warnings(self) -> None:
        self.warning_label.setVisible(False)
        self.warning_label.setText("")

    def set_result(self, result: dict | None, format_summary: str = "", warnings: list | None = None) -> None:
        """Populates the card from a check_link_status() result.

        `warnings` (PART 2): a list of short warning strings rendered as
        a dedicated chip line — e.g. "Missing FFmpeg", "Format unavailable",
        "Region-blocked source". Empty/None hides the row entirely so the
        card's normal state is unchanged.
        """
        self._stop_pulse()
        if warnings:
            self.set_warnings(warnings)
        else:
            self.clear_warnings()
        if not result or not result.get("valid"):
            message = (result or {}).get("error", "") or tr("Unknown error", "LinkCard")
            info = categorize_error(message)
            title = tr("Could not read this link", "LinkCard")
            if info.get("category") not in ("unknown", None):
                # A specific reason ("Login Required", "Video Unavailable")
                # tells the user more than the generic headline.
                title = translated_error_text(info)[0] or title
            self.title_label.setText(title)
            self.meta_label.setText(message)
            fixes = fix_actions_for(info.get("category"))
            self._set_fix(fixes[0] if fixes else None)
            self.format_label.setVisible(False)
            self.type_label.setVisible(False)
            self.clear_warnings()
            self.change_btn.setVisible(False)
            self.more_info_btn.setVisible(False)
            return

        self._set_fix(None)
        info = result.get("info") or {}
        self.title_label.setText(info.get("title") or self.url)
        parts = []
        if result.get("is_playlist"):
            count = result.get("playlist_count")
            parts.append(
                tr("Playlist · {count} videos", "LinkCard").format(
                    count=count if count is not None else "?",
                )
            )
        else:
            duration = info.get("duration_string") or format_duration(info.get("duration"))
            if duration and duration != "Unknown":
                parts.append(str(duration))
        if info.get("uploader"):
            parts.append(str(info["uploader"]))
        if result.get("website"):
            parts.append(str(result["website"]))
        # Per-video extras. Skipped for playlists - views/likes/upload
        # date belong to a specific video, not a playlist, and the
        # playlist path doesn't carry them anyway. Each is emitted only
        # when the extractor actually reported it, so a site that
        # doesn't publish view counts just gets a shorter row rather
        # than a row full of "Unknown".
        if not result.get("is_playlist"):
            view_count = info.get("view_count")
            if view_count is not None:
                parts.append(tr("{count} views", "LinkCard").format(count=format_count(view_count)))
            like_count = result.get("like_count")
            if like_count is not None:
                parts.append(tr("{count} likes", "LinkCard").format(count=format_count(like_count)))
            upload_date = result.get("upload_date")
            if upload_date:
                formatted_date = format_upload_date(upload_date)
                if formatted_date and formatted_date != "Unknown":
                    parts.append(formatted_date)
        self.meta_label.setText("  ·  ".join(parts))

        self.format_label.setText(format_summary or "")
        self.format_label.setVisible(bool(format_summary))
        if result.get("is_playlist"):
            kind = tr("Playlist", "LinkCard")
        elif result.get("direct"):
            kind = tr("File", "LinkCard")
        else:
            kind = tr("Video", "LinkCard")
        self.type_label.setText(kind)
        self.type_label.setVisible(True)
        # A plain file has no format to change: show its type icon, not a thumbnail.
        is_file = bool(result.get("direct"))
        self.change_btn.setVisible(not is_file)
        self.more_info_btn.setVisible(True)
        self.quick_btn.setVisible(True)
        self.select_box.setVisible(True)
        if is_file:
            self.set_kind_icon(str(result.get("file_kind") or "other"))

    def set_thumbnail(self, pixmap: QPixmap) -> None:
        """Renders pixmap into the fixed-size thumbnail slot at the
        display's device pixel ratio.

        The label is fixed at THUMB_WIDTH x THUMB_HEIGHT *logical*
        pixels. On a 2x display that's a 320x180 physical area - so we
        build a 320x180 physical canvas and tag it DPR=2. Qt paints it
        back into the 160x90 logical slot 1:1, no upscaling. Handing
        Qt a 160x90 DPR=1 pixmap instead would make it upscale 2x and
        look soft.

        Two things had to be coordinated for the offset math to work:

          * The incoming pixmap is re-tagged to DPR=1 first. It may
            have arrived carrying a DPR from somewhere else (main.py's
            old tagging, or a cache entry from a previous render on a
            different display) - if it did, its .width()/.height()
            would be physical but Qt would draw it at
            width/DPR logical, halving it. Normalizing to DPR=1 makes
            .width() authoritative.

          * After scaling, the scaled pixmap is tagged with the same
            DPR as the canvas, so drawPixmap draws it at exactly the
            physical size we asked scaled() to produce. Without this
            tag, drawPixmap would draw it at its *physical* size in
            the painter's logical coordinate system (which on a DPR=2
            canvas is only 160x90), and it would land outside the
            canvas.

        Both bugs and both fixes collapse to the same invariant: every
        pixmap that participates in the draw call must agree on what
        DPR it's being interpreted at.
        """
        if pixmap is None or pixmap.isNull():
            self._render_placeholder()
            return

        dpr = self._device_pixel_ratio()
        physical_w = int(round(self.THUMB_WIDTH * dpr))
        physical_h = int(round(self.THUMB_HEIGHT * dpr))

        # Normalize the source to DPR=1 so .width()/.height() mean
        # physical pixels.
        source = pixmap
        if source.devicePixelRatio() != 1.0:
            source = source.copy()
            source.setDevicePixelRatio(1.0)

        scaled = source.scaled(
            physical_w,
            physical_h,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        # Tag the scaled pixmap with the display DPR, so that on the
        # canvas below drawPixmap draws it at physical_w x physical_h
        # physical pixels (i.e. THUMB_WIDTH x THUMB_HEIGHT logical).
        scaled.setDevicePixelRatio(dpr)

        # Fixed-size canvas at the *physical* target size, tagged with
        # the display DPR. Its logical size is THUMB_WIDTH x
        # THUMB_HEIGHT, matching the label exactly.
        canvas = QPixmap(physical_w, physical_h)
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.transparent)

        painter = QPainter(canvas)
        # Painter coordinates on this canvas are logical (physical_w
        # / dpr). scaled's logical size is scaled.width()/dpr, so
        # centering has to happen in logical units, not physical.
        scaled_logical_w = scaled.width() / dpr
        scaled_logical_h = scaled.height() / dpr
        x = int(round((self.THUMB_WIDTH - scaled_logical_w) / 2))
        y = int(round((self.THUMB_HEIGHT - scaled_logical_h) / 2))
        painter.drawPixmap(x, y, scaled)
        painter.end()
        self.thumbnail.setPixmap(canvas)

    def set_kind_icon(self, kind: str) -> None:
        """Shows a file-type icon (disc, zipped folder...) where a video's thumbnail would go."""
        self.thumbnail.setPixmap(
            ui_kit.file_kind_pixmap(kind, self.THUMB_WIDTH, self.THUMB_HEIGHT, self._device_pixel_ratio())
        )

    def _render_placeholder(self) -> None:
        # Same DPR-aware construction as set_thumbnail, minus the
        # source scaling: on a 2x display a DPR=1 pixmap would fill
        # only the top-left quarter of the slot, so the grey box
        # would look wrong every time a link was being checked.
        dpr = self._device_pixel_ratio()
        physical_w = int(round(self.THUMB_WIDTH * dpr))
        physical_h = int(round(self.THUMB_HEIGHT * dpr))
        pixmap = QPixmap(physical_w, physical_h)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(QColor(0, 0, 0, 30))
        self.thumbnail.setPixmap(pixmap)

    # ------------------------------------------------------------------
    # Click handling
    # ------------------------------------------------------------------

    def mouseReleaseEvent(self, event) -> None:
        # Only treat a release as a click if it lands inside the card
        # rect - matches ui_kit.Card's behavior so a drag-away doesn't
        # spuriously select.
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.url)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        # Enter/Return/Space activate the card, matching ui_kit.Card
        # and the platform convention for a focusable "row". The same
        # clicked(url) signal the mouse handler emits is used here, so
        # callers don't have to distinguish mouse activation from
        # keyboard activation.
        #
        # Numpad Enter arrives as Key_Enter on some platforms and as
        # Key_Return on others - both are handled rather than guessing.
        if focus_sibling_card(self, event.key()):
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.url)
            event.accept()
            return
        super().keyPressEvent(event)
