"""Kit pieces with no theme dependency: flow layout, URL drop box, nav delegate (split from kit.py)."""
from PySide6.QtCore import (
    QPoint,
    QRect,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QPlainTextEdit,
    QLayout,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)
from pathlib import Path
from typing import Dict, List
from core.utils import extract_urls_from_text, normalize_url, validate_url


class NavItemDelegate(QStyledItemDelegate):
    """Painter for the Queue nav row's live badge.

    Why a delegate rather than a QLabel overlay or setItemWidget:
      - An overlay needs manual positioning that drifts when QSS padding
        changes or a future phase adds a scroll area.
      - setItemWidget puts a child widget on top of the row, which stops
        QListWidget::item:selected from painting (the container fill
        disappears behind the child widget).
      - A QStyledItemDelegate is the standard Qt mechanism for exactly
        this: it participates in the widget's own repaint cycle, has the
        row rect handed to it, and needs no positioning state.
    """

    BADGE_MARGIN_RIGHT = 10
    BADGE_HEIGHT = 18
    BADGE_MIN_WIDTH = 22
    BADGE_TEXT_PADDING = 8
    BADGE_MAX_DISPLAY = 99

    def __init__(self, parent=None):
        super().__init__(parent)
        self._badges: Dict[int, int] = {}
        self._badge_bg = "#6750A4"
        self._badge_fg = "#FFFFFF"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_badge(self, row: int, count: int) -> None:
        """Show a badge on `row`. count <= 0 removes it."""
        if count and count > 0:
            self._badges[row] = int(count)
        else:
            self._badges.pop(row, None)

    def set_colors(self, background: str, foreground: str) -> None:
        """Called from the theme-change handler. QSS can't target an
        arbitrary per-item badge, so the palette is pushed here in
        Python where the delegate has row context."""
        self._badge_bg = background
        self._badge_fg = foreground

    def badge_count(self, row: int) -> int:
        """Read the current count for a row (0 when no badge)."""
        return self._badges.get(row, 0)

    # ------------------------------------------------------------------
    # QStyledItemDelegate
    # ------------------------------------------------------------------

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        super().paint(painter, option, index)
        self._paint_badge(painter, option, index)

    def _paint_badge(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        count = self._badges.get(index.row())
        if not count:
            return

        text = (
            f"{self.BADGE_MAX_DISPLAY}+"
            if count > self.BADGE_MAX_DISPLAY else str(count)
        )

        # Derived from the item's own font so a user with a scaled system
        # font gets a proportional badge, not one clipped inside a
        # hardcoded pill.
        font = QFont(option.font)
        font.setBold(True)
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))

        painter.save()
        painter.setFont(font)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(text)
        badge_width = max(self.BADGE_MIN_WIDTH, text_width + self.BADGE_TEXT_PADDING)
        badge_rect = QRect(
            option.rect.right() - badge_width - self.BADGE_MARGIN_RIGHT,
            option.rect.top() + (option.rect.height() - self.BADGE_HEIGHT) // 2,
            badge_width,
            self.BADGE_HEIGHT,
        )

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._badge_bg))
        radius = self.BADGE_HEIGHT // 2
        painter.drawRoundedRect(badge_rect, radius, radius)

        painter.setPen(QColor(self._badge_fg))
        painter.drawText(badge_rect, Qt.AlignCenter, text)

        painter.restore()


def _read_text_file_safely(path: str, max_bytes: int = 1024 * 1024) -> str:
    """L4: read at most `max_bytes` of a .txt file, silently truncating
    anything past the cap. A dropped 500 MB log file would otherwise
    be read fully and regex-scanned synchronously, freezing the UI."""
    try:
        with open(path, "rb") as f:
            data = f.read(max_bytes)
        return data.decode("utf-8-sig", errors="ignore")
    except OSError:
        return ""


def _extract_urls_from_mime(mime) -> List[str]:
    urls: List[str] = []
    if mime.hasUrls():
        for qurl in mime.urls():
            if qurl.isLocalFile() and Path(qurl.toLocalFile()).suffix.lower() == ".txt":
                text = _read_text_file_safely(qurl.toLocalFile())
                if not text:
                    continue
                urls.extend(extract_urls_from_text(text))
                for line in text.splitlines():
                    candidate = line.strip()
                    if validate_url(candidate)[0]:
                        urls.append(validate_url(candidate)[1])
                continue
            text = qurl.toString()
            if text:
                urls.append(text)
    if mime.hasText():
        extracted = extract_urls_from_text(mime.text())
        urls.extend(extracted)
        if not extracted:
            urls.extend(
                validate_url(line.strip())[1]
                for line in mime.text().splitlines()
                if validate_url(line.strip())[0]
            )

    # M19: normalize and validate each candidate, then keep the
    # *validated* form (which has trailing sentence punctuation
    # stripped and a scheme added) rather than the raw input. This
    # matches what main._extract_url_candidates already does for URLs
    # typed into the box, so a URL pasted via drag-and-drop ends up
    # in the same shape as one typed by hand.
    from urllib.parse import urlparse as _urlparse
    unique = []
    seen = set()
    for url in urls:
        ok, checked = validate_url(url)
        if not ok:
            continue
        # L4: drop non-http(s). validate_url accepts ftp:// (a valid URL
        # form), but the download tab and yt-dlp don't — passing it
        # through only creates a guaranteed-failing link check.
        if _urlparse(checked).scheme not in ("http", "https"):
            continue
        key = normalize_url(checked)
        if key and key not in seen:
            seen.add(key)
            unique.append(checked)
    return unique


class UrlDropTextEdit(QPlainTextEdit):
    urls_dropped = Signal(list)  # emitted with the list[str] of dropped lines, after insertion

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        urls = _extract_urls_from_mime(event.mimeData())
        if not urls:
            super().dropEvent(event)
            return
        event.acceptProposedAction()
        self.add_urls(urls)

    def add_urls(self, urls: List[str]) -> int:
        """Append ``urls`` not already present, one per line. Returns how
        many were added. Shared by this box's own drop handler and the
        main window's drop-anywhere handler."""
        existing = self.toPlainText()
        existing_lines = set(existing.splitlines())
        new_lines = [u for u in urls if u not in existing_lines]
        if new_lines:
            # L4: insert at the cursor so the user's selection, cursor
            # position, and undo history are preserved. setPlainText
            # wiped all three and left the caret at the end of the
            # rewritten document.
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            if existing.strip() and not existing.endswith("\n"):
                cursor.insertText("\n")
            cursor.insertText("\n".join(new_lines))
            self.setTextCursor(cursor)
        return len(new_lines)
        self.urls_dropped.emit(urls)


class FlowLayout(QLayout):
    """Lays widgets out left to right and wraps to a new row when the width runs out.

    Used where a fixed row used to force a horizontal scrollbar or clip button
    labels (tool cards, the torrent toolbar)."""

    def __init__(self, parent=None, h_spacing: int = 8, v_spacing: int = 8) -> None:
        super().__init__(parent)
        self._items: list = []
        self._h = h_spacing
        self._v = v_spacing

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._layout(rect, apply=True)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _layout(self, rect: QRect, apply: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, row_height = area.x(), area.y(), 0
        for item in self._items:
            if item.widget() is not None and item.widget().isHidden():
                continue
            hint = item.sizeHint()
            if item.hasHeightForWidth():          # word-wrapped text needs more height at this width
                hint.setHeight(max(hint.height(), item.heightForWidth(hint.width())))
            if x + hint.width() > area.right() + 1 and row_height > 0:
                x = area.x()
                y += row_height + self._v
                row_height = 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._h
            row_height = max(row_height, hint.height())
        return y + row_height - rect.y() + m.bottom()
