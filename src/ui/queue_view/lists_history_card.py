"""History entry card: status + verification at a glance.

Split out of lists.py; everything here is still importable from lists."""

from ui.toolkit import kit as ui_kit
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
)
from typing import Optional
from core.base import (
    tr,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
class _FacadeProxy:
    """Former module names (e.g. icons.pixmap) resolve through the facade at call time."""

    def __getattr__(self, name):
        import importlib
        return getattr(importlib.import_module("ui.queue_view.lists"), name)


library_dialogs = _FacadeProxy()


def _status_pill_colors(status: str) -> tuple:
    """(bg, fg) for the status pill and status dot, matched to the
    queue card's left-border colour coding so Completed is always green,
    Failed always red, Canceled always amber, across both themes."""
    dark = ui_kit.current_theme() == "dark"
    if status == "Completed":
        return ("#6DD58C", "#0A2818") if dark else ("#146C2E", "#FFFFFF")
    if status == "Failed":
        return ("#F2B8B5", "#3A0A07") if dark else ("#B3261E", "#FFFFFF")
    if status == "Canceled":
        return ("#F5BD6F", "#3A1F00") if dark else ("#8A5100", "#FFFFFF")
    return ("#CAC4D0", "#1D1B20") if dark else ("#49454F", "#FFFFFF")


def _verification_text_and_color(entry: dict) -> tuple:
    """(text, colour) for the verification chip. Empty text means the
    entry has no verification status recorded, so the chip is hidden."""
    status = entry.get("verification_status")
    dark = ui_kit.current_theme() == "dark"
    if status == "passed":
        return "\u2713 " + tr("Verified", "HistoryWidget"), ("#6DD58C" if dark else "#146C2E")
    if status == "failed":
        return "\u26a0 " + tr("Verification failed", "HistoryWidget"), ("#F2B8B5" if dark else "#B3261E")
    if status == "unavailable":
        return "\u2013 " + tr("Could not verify", "HistoryWidget"), ("#F5BD6F" if dark else "#8A5100")
    if status == "skipped":
        return "\u2013 " + tr("Skipped", "HistoryWidget"), "#CAC4D0" if dark else "#49454F"
    return "", ""


class HistoryCard(QFrame):
    """One history entry as a card.

    Layout: [status dot] [title + status pill + verification chip] [⋯]
                    [website · date · size · format]

    Signals:
      clicked(entry_id)              a click anywhere on the card
      double_clicked(entry_id)       opens the containing folder
      redownload_clicked(entry_id)   the quick "Download again" button
      menu_requested(entry_id, pos)  the ⋯ menu button, with the global
                                     screen position to open the menu at
    """

    clicked = Signal(str)
    double_clicked = Signal(str)
    redownload_clicked = Signal(str)
    menu_requested = Signal(str, QPoint)
    # (entry_id, action) with action one of play / folder / copy / favorite
    action_clicked = Signal(str, str)

    def __init__(self, entry_id: str, parent=None):
        super().__init__(parent)
        self.entry_id = entry_id
        self.setProperty("historyCard", True)
        self.setProperty("selected", False)
        self.setFrameShape(QFrame.NoFrame)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(72)
        # StrongFocus so the card is Tab-reachable and the
        #   QFrame[historyCard="true"]:focus
        # QSS rule renders. Same reasoning as QueueItemCard: the rule
        # existed but was never applied because focus was impossible.
        self.setFocusPolicy(Qt.StrongFocus)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 8, 10)
        layout.setSpacing(14)

        # Small colour-coded dot so status is readable before the pill.
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(12, 12)
        layout.addWidget(self.status_dot, 0, Qt.AlignTop)

        # Middle: title row + meta row.
        middle = QVBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.title_label = QLabel()
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "title")
        self.title_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top_row.addWidget(self.title_label, 1)

        self.status_chip = QLabel()
        self.status_chip.setTextFormat(Qt.PlainText)
        top_row.addWidget(self.status_chip, 0, Qt.AlignTop)

        self.verification_chip = QLabel()
        self.verification_chip.setVisible(False)
        top_row.addWidget(self.verification_chip, 0, Qt.AlignTop)

        middle.addLayout(top_row)

        self.meta_label = QLabel()
        self.meta_label.setTextFormat(Qt.PlainText)
        self.meta_label.setProperty("role", "muted")
        middle.addWidget(self.meta_label)

        layout.addLayout(middle, 1)

        # Quick actions. Play / folder / copy only make sense for a finished
        # download that has a file; they are hidden otherwise.
        self.quick_buttons = {}
        for action, icon, tip in (
            ("favorite", "star", tr("Favourite", "HistoryWidget")),
            ("play", "play", tr("Play", "HistoryWidget")),
            ("folder", "folder-open", tr("Show in folder", "HistoryWidget")),
            ("copy", "copy", tr("Copy path", "HistoryWidget")),
        ):
            button = ui_kit.icon_button(icon, tip)
            button.clicked.connect(lambda _c=False, a=action: self.action_clicked.emit(self.entry_id, a))
            layout.addWidget(button, 0, Qt.AlignTop)
            self.quick_buttons[action] = button

        # Right: download-again + menu.
        self.redownload_btn = ui_kit.icon_button(
            "rotate-ccw", tr("Download again", "HistoryWidget"),
        )
        self.redownload_btn.clicked.connect(
            lambda: self.redownload_clicked.emit(self.entry_id)
        )
        layout.addWidget(self.redownload_btn, 0, Qt.AlignTop)

        self.menu_btn = ui_kit.icon_button("ellipsis", tr("More actions", "HistoryWidget"))
        self.menu_btn.clicked.connect(self._on_menu_clicked)
        layout.addWidget(self.menu_btn, 0, Qt.AlignTop)

        # Remember the last entry we rendered so a theme change can
        # re-run update_from_entry and pick up the new palette. The
        # status pill and verification chip use the current theme's
        # light/dark variants of the success/danger/warning colors,
        # but they're computed once per update_from_entry call - the
        # inline stylesheets set on the labels don't re-evaluate on
        # their own. A bound-method connection is dropped when the
        # widget is destroyed, so no leak and no dangling signal.
        self._last_entry: Optional[dict] = None
        ui_kit.theme_changed().connect(self._on_theme_changed)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _on_theme_changed(self, _name: str) -> None:
        """Re-render the card's inline stylesheets when the theme flips.

        The status pill and verification chip colors are looked up
        from the palette on every update_from_entry call, but the
        resulting hex strings are baked into per-label stylesheets -
        they don't reference the theme, so the only way to change them
        is to re-run the renderer. Without this, switching to dark
        mode left every existing card with its light-theme colors
        until the user closed and reopened the History page."""
        if self._last_entry is not None:
            self.update_from_entry(self._last_entry)

    def update_from_entry(self, entry: dict) -> None:
        self._last_entry = entry
        status = entry.get("status", "")
        bg, fg = _status_pill_colors(status)

        self.status_dot.setStyleSheet(f"background: {bg}; border-radius: 6px;")

        raw_title = str(entry.get("title") or "Unknown")
        display_title = raw_title if len(raw_title) <= 100 else raw_title[:97] + "\u2026"
        marks = ("\u2605 " if entry.get("favorite") else "") + ("\u2691 " if entry.get("watch_later") else "")
        self.title_label.setText(marks + display_title)
        has_file = status == "Completed" and bool(entry.get("file_path"))
        for action in ("play", "folder", "copy"):
            self.quick_buttons[action].setVisible(has_file)
        self.quick_buttons["favorite"].setToolTip(
            tr("Remove from favourites", "HistoryWidget") if entry.get("favorite")
            else tr("Add to favourites", "HistoryWidget"))
        self.title_label.setToolTip(raw_title)

        # Item 7: same colour-blind-safe rule as the queue card - glyph
        # plus text, not colour alone. Distinct shapes so greyscale
        # printing also works.
        self.status_chip.setText({
            "Completed": "\u2713 " + tr("Completed", "HistoryWidget"),
            "Failed": "\u2717 " + tr("Failed", "HistoryWidget"),
            "Canceled": "\u2715 " + tr("Canceled", "HistoryWidget"),
        }.get(status, status or "?"))
        self.status_chip.setStyleSheet(
            f"background: {bg}; color: {fg}; "
            "border-radius: 10px; padding: 3px 10px; font-weight: 600;"
        )

        vtext, vcolor = _verification_text_and_color(entry)
        if vtext:
            self.verification_chip.setText(vtext)
            self.verification_chip.setStyleSheet(
                f"color: {vcolor}; font-weight: 600; padding: 3px 6px;"
            )
            self.verification_chip.setVisible(True)
        else:
            self.verification_chip.setVisible(False)

        parts = []
        # Item 6: format-fallback warning goes first (most actionable).
        if entry.get("format_warning"):
            parts.append(f"\u26a0 {entry['format_warning']}")
        for key in ("website", "date", "size", "format"):
            value = entry.get(key)
            if value:
                if key == "date":
                    from core.utils import format_date_localized
                    value = format_date_localized(str(value))
                parts.append(str(value))
        from core.downloads.services import entry_tags
        tags = entry_tags(entry)
        if tags:
            parts.append(" ".join("#" + t.replace(" ", "_") for t in tags))
        self.meta_label.setText("  \u00b7  ".join(parts))

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _on_menu_clicked(self) -> None:
        pos = self.menu_btn.mapToGlobal(QPoint(self.menu_btn.width(), self.menu_btn.height()))
        self.menu_requested.emit(self.entry_id, pos)

    def mouseReleaseEvent(self, event) -> None:
        if (event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit(self.entry_id)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        # Enter/Return/Space activate the card, matching LinkCard,
        # QueueItemCard, and ui_kit.Card. The redownload and menu
        # buttons on the right of the card are themselves focusable,
        # so Tab within the card reaches them; this handler only runs
        # when the card itself is focused.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.entry_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit(self.entry_id)
        super().mouseDoubleClickEvent(event)
