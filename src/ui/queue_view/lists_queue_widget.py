"""The queue list widget.

Split out of lists_queue.py; everything here is still importable from lists_queue."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget,
)

from ui.queue_view.lists_queue_actions import QueueActionsMixin
from ui.queue_view.lists_queue_build import QueueBuildMixin
from ui.queue_view.lists_queue_state import QueueStateMixin


class QueueWidget(QueueBuildMixin, QueueActionsMixin, QueueStateMixin, QWidget):
    """QueueWidget

    The methods live in the mixins above, one file per area; the order matters only for super() calls."""

    open_folder_requested = Signal(str)
    # Item 47: emitted from the More menu with a format string.
    report_export_requested = Signal(str)
    # A one-click fix chosen on a failed item: (action id, item id). The
    # main window maps ids from core.utils to real handlers.
    fix_action_requested = Signal(str, str)

    VIEW_CARDS = "cards"
    VIEW_TABLE = "table"
