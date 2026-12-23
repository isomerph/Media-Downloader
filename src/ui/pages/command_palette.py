"""Power-user tools (Part 6) (split out of panels.py)."""

from collections.abc import Sequence

from PySide6.QtCore import (
    QEvent,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QStyle,
    QStyledItemDelegate,
    QWidget,
)

from core import utils as cs
from core.base import (
    tr,
)
from core.processing import media as raw_options
from core.system import suppressed
from ui.pages.simple_panel import _tr
from ui.toolkit import kit as icons
from ui.toolkit.kit import ExpressiveDialog, TextField, color, pal

# ============================================================================
# command_palette - Power-user tools (Part 6).
# ============================================================================

ROLE_COMMAND = Qt.UserRole + 1


class _CommandDelegate(QStyledItemDelegate):
    ROW_H = 48

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), self.ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        palette = pal()
        command: cs.Command = index.data(ROLE_COMMAND)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        row = QRectF(option.rect).adjusted(4, 2, -4, -2)
        path = QPainterPath()
        path.addRoundedRect(row, 14, 14)
        if selected:
            painter.fillPath(path, QColor(palette["container"]))
        elif hover:
            painter.fillPath(path, color(palette["fg"], 0.06))
        fg = palette["on_container"] if selected else palette["fg"]
        left = row.left() + 14
        if command.icon and icons.has_symbol(command.icon):
            pixmap = icons.pixmap(command.icon, palette["accent"] if selected else palette["muted"], 20, 2)
            painter.drawPixmap(int(left), int(row.center().y() - 10), pixmap)
        left += 34
        right = row.right() - 14
        if command.shortcut:
            font = QFont(option.font)
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(command.shortcut) + 16
            chip = QRectF(right - width, row.center().y() - 11, width, 22)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["surface_container_high"]))
            painter.drawRoundedRect(chip, 8, 8)
            painter.setPen(QColor(palette["muted"]))
            painter.drawText(chip, Qt.AlignCenter, command.shortcut)
            right = chip.left() - 12
        if command.group:
            font = QFont(option.font)
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(command.group)
            painter.setPen(QColor(palette["muted"]))
            painter.drawText(
                QRectF(right - width, row.top(), width, row.height()), Qt.AlignVCenter | Qt.AlignRight, command.group
            )
            right -= width + 16
        font = QFont(option.font)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(fg))
        title = painter.fontMetrics().elidedText(command.title, Qt.ElideRight, int(max(0, right - left)))
        painter.drawText(
            QRectF(left, row.top(), max(0.0, right - left), row.height()), Qt.AlignVCenter | Qt.AlignLeft, title
        )
        painter.restore()


class CommandPalette(ExpressiveDialog):
    def __init__(
        self,
        commands: Sequence[cs.Command],
        recent: Sequence[str] = (),
        parent: QWidget | None = None,
        extra=None,
    ):
        super().__init__(parent, _tr("Command palette"), width=560, closable=False)
        self._commands = list(commands)
        self._recent = list(recent)
        self._extra = extra  # query -> more commands (matches in the queue and History)
        self._chosen: cs.Command | None = None
        self.header.setVisible(False)
        self.footer.setVisible(False)
        self.body_layout.setContentsMargins(16, 16, 16, 12)

        self.search = TextField(_tr("Type a command, or search your downloads"), icon="search", clearable=True)
        self.search.textChanged.connect(self._refilter)
        self.search.edit.installEventFilter(self)
        self.body_layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setItemDelegate(_CommandDelegate(self.list))
        self.list.setFrameShape(QListWidget.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setMinimumHeight(8 * _CommandDelegate.ROW_H)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(lambda _item: self._accept_current())
        self.body_layout.addWidget(self.list, 1)

        self.empty = None
        self._refilter()
        self.search.setFocus()

    # -- public ---------------------------------------------------------------------

    def chosen(self) -> cs.Command | None:
        return self._chosen

    def visible_ids(self) -> list[str]:
        return [self.list.item(i).data(ROLE_COMMAND).id for i in range(self.list.count())]

    # -- internals ------------------------------------------------------------------

    def _refilter(self, *_args) -> None:
        self.list.clear()
        found = list(cs.rank(self._commands, self.search.text(), self._recent))
        if self._extra is not None and self.search.text().strip():
            try:
                found += list(self._extra(self.search.text()))
            except Exception:  # noqa: BLE001 - a failing search must not break the palette
                suppressed.note()
        for command in found:
            item = QListWidgetItem()
            item.setData(ROLE_COMMAND, command)
            item.setData(Qt.AccessibleTextRole, f"{command.group} {command.title}")
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _move(self, delta: int) -> None:
        count = self.list.count()
        if count:
            self.list.setCurrentRow(max(0, min(count - 1, self.list.currentRow() + delta)))

    def _accept_current(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        self._chosen = item.data(ROLE_COMMAND)
        self.accept()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.search.edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Down:
                self._move(1)
                return True
            if key == Qt.Key_Up:
                self._move(-1)
                return True
            if key in (Qt.Key_PageDown, Qt.Key_PageUp):
                self._move(6 if key == Qt.Key_PageDown else -6)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._accept_current()
                return True
        return super().eventFilter(obj, event)


def run_palette(parent: QWidget, commands: Sequence[cs.Command], recent: list[str], extra=None) -> str | None:
    """Open the palette; run the chosen command after it has closed (so a command
    may open its own dialog). Returns the command id, and moves it to the front
    of `recent`."""
    palette_dialog = CommandPalette(commands, recent, parent, extra)
    if not palette_dialog.exec():
        return None
    command = palette_dialog.chosen()
    if command is None:
        return None
    if not command.id.startswith("result."):  # found items are not remembered as commands
        if command.id in recent:
            recent.remove(command.id)
        recent.insert(0, command.id)
        del recent[12:]
    if command.run is not None:
        QTimer.singleShot(0, command.run)
    return command.id


# ---------------------------------------------------------------------------
# Raw yt-dlp options
# ---------------------------------------------------------------------------


class RawOptionsDialog(ExpressiveDialog):
    EXAMPLE = (
        "# One or more yt-dlp flags per line. Lines starting with # are notes.\n"
        "--limit-rate 2M\n"
        "--sleep-interval 3\n"
        '-S "res:720,codec:h264"\n'
    )

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(parent, _tr("Raw yt-dlp options"), width=640, icon="terminal")
        self.set_message(
            _tr(
                "Advanced. These flags are added to every download. The app keeps control of "
                "file names, folders and updates."
            )
        )
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(self.EXAMPLE)
        self.editor.setPlainText(text)
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.editor.setMinimumHeight(180)
        self.editor.setTabChangesFocus(True)
        self.editor.setAccessibleName(_tr("Raw yt-dlp options"))
        self.body_layout.addWidget(self.editor, 1)
        self.status = self.set_message("")
        self.status.setProperty("role", "muted")
        self.clear_button = self.add_button(_tr("Clear"), "text", on_click=lambda: self.editor.setPlainText(""))
        self.footer_layout.addStretch(0)
        self.add_button(_tr("Cancel"), "text", role="reject")
        self.save_button = self.add_button(_tr("Save"), "accent", role="accept", default=True)
        self.editor.textChanged.connect(self._validate)
        self._validate()
        self.editor.setFocus()

    def text(self) -> str:
        return self.editor.toPlainText()

    def result_options(self) -> "raw_options.RawOptions":
        return raw_options.parse(self.text())

    def _validate(self) -> None:
        result = raw_options.parse(self.text())
        self.save_button.setEnabled(result.ok)
        if not result.ok:
            self.status.setStyleSheet(f"color: {pal()['danger']};")
            self.status.setText("\n".join(result.errors[:4]))
        else:
            self.status.setStyleSheet("")
            if not self.text().strip():
                message = _tr("No extra options.")
            else:
                message = tr("{n} option(s) will be applied.", "MainWindow").format(n=result.count)
            if result.warnings:
                message += "\n" + "\n".join(result.warnings[:4])
            self.status.setText(message)
