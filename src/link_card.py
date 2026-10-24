"""
One detected-link card: thumbnail + title + meta line + a compact
"1080p · H.264 · MP4"-style format summary. Replaces the visible
VideoTabWidget from earlier phases - the card is a read-only summary,
and format editing happens in FormatDialog (opened by the card's
"Change format" button).
"""

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from utils import format_duration, format_count, format_upload_date
from i18n import tr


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
        self.title_label.setProperty("role", "title")
        self.title_label.setWordWrap(True)
        text_column.addWidget(self.title_label)

        self.meta_label = QLabel(url)
        self.meta_label.setProperty("role", "muted")
        self.meta_label.setWordWrap(True)
        text_column.addWidget(self.meta_label)

        self.format_label = QLabel("")
        self.format_label.setProperty("role", "chip")
        self.format_label.setVisible(False)
        text_column.addWidget(self.format_label, 0, Qt.AlignLeft)

        text_column.addStretch(1)
        layout.addLayout(text_column, 1)

        self.more_info_btn = QPushButton(tr("More info", "LinkCard"))
        self.more_info_btn.setProperty("variant", "text")
        self.more_info_btn.setVisible(False)
        self.more_info_btn.clicked.connect(
            lambda: self.more_info_requested.emit(self.url)
        )
        layout.addWidget(self.more_info_btn, 0, Qt.AlignVCenter)

        self.change_btn = QPushButton(tr("Change format", "LinkCard"))
        self.change_btn.setProperty("variant", "text")
        self.change_btn.setVisible(False)
        self.change_btn.clicked.connect(
            lambda: self.change_format_requested.emit(self.url)
        )
        layout.addWidget(self.change_btn, 0, Qt.AlignVCenter)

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

    def set_checking(self) -> None:
        self.title_label.setText(tr("Checking link...", "LinkCard"))
        self.meta_label.setText(self.url)
        self.format_label.setVisible(False)
        self.change_btn.setVisible(False)
        self.more_info_btn.setVisible(False)

    def set_warnings(self, warnings: list) -> None:
        """Render or refresh the warning chip row (PART 2)."""
        # Lazy: the chip row lives in the text column, but its widget
        # is only created the first time a warning is present. This
        # keeps the card's construction path untouched for the common
        # no-warning case.
        if not hasattr(self, "_warning_label"):
            layout = self.title_label.parentWidget().layout() if False else None
            from PySide6.QtWidgets import QLabel as _QLabel
            self._warning_label = _QLabel()
            self._warning_label.setProperty("role", "chip")
            self._warning_label.setWordWrap(True)
            # Insert directly under the format chip.
            text_column = self.format_label.parentWidget()
            _ = text_column  # not reliable; fall back to layout insert
            try:
                # The card's text column is a QVBoxLayout attached to
                # an unnamed QWidget. Locate it by walking up from
                # format_label, which is always in that column.
                container = self.format_label.parent()
                vbox = container.layout()
                if vbox is not None:
                    idx = vbox.indexOf(self.format_label)
                    vbox.insertWidget(idx + 1, self._warning_label)
                else:
                    # Very defensive: format_label has no layout parent
                    # (shouldn't happen with current construction). Put
                    # the label wherever Qt allows.
                    self._warning_label.setParent(self)
            except (AttributeError, RuntimeError):
                pass
        self._warning_label.setText("  ·  ".join(warnings))
        self._warning_label.setVisible(True)

    def clear_warnings(self) -> None:
        if hasattr(self, "_warning_label"):
            self._warning_label.setVisible(False)

    def set_result(self, result: Optional[dict], format_summary: str = "",
                   warnings: Optional[list] = None) -> None:
        """Populates the card from a check_link_status() result.

        `warnings` (PART 2): a list of short warning strings rendered as
        a dedicated chip line — e.g. "Missing FFmpeg", "Format unavailable",
        "Region-blocked source". Empty/None hides the row entirely so the
        card's normal state is unchanged.
        """
        if warnings:
            self.set_warnings(warnings)
        else:
            self.clear_warnings()
        if not result or not result.get("valid"):
            self.title_label.setText(tr("Could not read this link", "LinkCard"))
            message = (result or {}).get("error", "") or tr("Unknown error", "LinkCard")
            self.meta_label.setText(message)
            self.format_label.setVisible(False)
            self.change_btn.setVisible(False)
            self.more_info_btn.setVisible(False)
            return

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
                parts.append(
                    tr("{count} views", "LinkCard").format(count=format_count(view_count))
                )
            like_count = result.get("like_count")
            if like_count is not None:
                parts.append(
                    tr("{count} likes", "LinkCard").format(count=format_count(like_count))
                )
            upload_date = result.get("upload_date")
            if upload_date:
                formatted_date = format_upload_date(upload_date)
                if formatted_date and formatted_date != "Unknown":
                    parts.append(formatted_date)
        self.meta_label.setText("  ·  ".join(parts))

        self.format_label.setText(format_summary or "")
        self.format_label.setVisible(bool(format_summary))
        self.change_btn.setVisible(True)
        self.more_info_btn.setVisible(True)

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
            physical_w, physical_h, Qt.KeepAspectRatio, Qt.SmoothTransformation,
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
        if (event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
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
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.url)
            event.accept()
            return
        super().keyPressEvent(event)