"""Staged, categorized download options shown only when requested.

Split out of dialogs.py; everything here is still importable from dialogs."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    tr,
)
from ui.pages.panels import OptionsPanel


class AdvancedOptionsDialog(QDialog):
    tools_requested = Signal()

    def __init__(
        self, settings: dict, quick_preset: str = "", initial_category: str = "", parent: QWidget | None = None
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Advanced Download Options", "AdvancedOptions"))
        self.resize(1060, 680)
        self.setMinimumSize(720, 420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.options_panel = OptionsPanel()
        self.options_panel.apply_settings(settings)
        self.options_panel.quality_preset_combo.setCurrentText(quick_preset)
        self.options_panel.toggle_btn.setChecked(True)
        self.options_panel.toggle_btn.hide()  # always expanded here

        developer_page = QWidget()
        developer_layout = QVBoxLayout(developer_page)
        developer_layout.addWidget(
            QLabel(
                tr(
                    "Dependency checks are in Settings. The technical log is under Settings > Developer.",
                    "AdvancedOptions",
                )
            )
        )
        developer_layout.addWidget(
            QPushButton(
                tr("Open diagnostics and logs", "AdvancedOptions"),
                clicked=self._open_tools,
            )
        )
        developer_layout.addStretch(1)
        self.options_panel._collapsed_frame.addTab(
            developer_page,
            tr("Developer", "AdvancedOptions"),
        )
        category_index = (
            next(
                (
                    index
                    for index in range(self.options_panel._collapsed_frame.count())
                    if self.options_panel._collapsed_frame.tabText(index) == tr(initial_category, "OptionsPanel")
                ),
                -1,
            )
            if initial_category
            else -1
        )
        if category_index >= 0:
            self.options_panel._collapsed_frame.setCurrentIndex(category_index)

        scroll.setWidget(self.options_panel)
        layout.addWidget(scroll, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "AdvancedOptions"))
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(cancel_btn)
        apply_btn = QPushButton(tr("Apply", "AdvancedOptions"))
        apply_btn.setProperty("variant", "accent")
        apply_btn.clicked.connect(self.accept)
        buttons.addWidget(apply_btn)
        layout.addLayout(buttons)
        self.finished.connect(self.deleteLater)

    def _open_tools(self) -> None:
        self.tools_requested.emit()
        self.reject()
