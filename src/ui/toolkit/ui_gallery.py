"""Developer tool: shows every design-system component in one window (split out of tools)."""

import os
import time
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QProgressBar,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui.toolkit import kit as icons
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit


def _section(title: str, *widgets) -> QGroupBox:
    box = QGroupBox(title)
    layout = QHBoxLayout(box)
    layout.setSpacing(10)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch(1)
    return box


def _checked(widget):
    widget.setChecked(True)
    return widget


class Gallery(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Design system gallery")
        self.resize(1100, 1500)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.setCentralWidget(scroll)
        page = QWidget()
        scroll.setWidget(page)
        root = QVBoxLayout(page)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        root.addWidget(ui_kit.page_header("Design system", "Tokens, controls and components"))

        more = QToolButton()
        more.setText("More")
        more.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(more)
        menu.addAction("Re-verify selected")
        menu.addAction("Export report...")
        more.setMenu(menu)
        root.addWidget(
            _section(
                "Buttons",
                ui_kit.IconPushButton("Download", "download", "accent"),
                ui_kit.IconPushButton("Add link", "plus", "tonal"),
                ui_kit.IconPushButton("Browse", "folder-open"),
                ui_kit.IconPushButton("Learn more", "external-link", "text"),
                ui_kit.IconPushButton("Delete", "trash-2", "danger"),
                more,
                ui_kit.icon_button("play", "Resume"),
                ui_kit.icon_button("pause", "Pause"),
                ui_kit.icon_button("rotate-ccw", "Retry"),
                ui_kit.icon_button("ellipsis", "More actions"),
            )
        )

        variant_widgets = []
        for variant in ("accent", "tonal", "danger", "text", None):
            for enabled in (True, False):
                label = (variant or "default").capitalize() + ("" if enabled else " (disabled)")
                button = ui_kit.IconPushButton(label, "download", variant)
                button.setEnabled(enabled)
                variant_widgets.append(button)
        root.addWidget(_section("Button variants and states", *variant_widgets))

        combo = QComboBox()
        combo.addItems(["Best quality", "1080p", "720p"])
        spin = QSpinBox()
        spin.setValue(4)
        root.addWidget(
            _section(
                "Inputs",
                QLineEdit("https://example.com/watch?v=abc"),
                combo,
                spin,
                QCheckBox("Embed metadata"),
                _checked(QCheckBox("Verify automatically")),
                QRadioButton("Video"),
                _checked(QRadioButton("Audio only")),
            )
        )

        progress = QProgressBar()
        progress.setValue(62)
        progress.setFixedWidth(240)
        root.addWidget(_section("Status", ui_kit.Chip("1080p"), ui_kit.Chip("MP4"), ui_kit.Chip("Verified"), progress))

        card = ui_kit.Card()
        title = QLabel("Sample video title that is fairly long")
        title.setProperty("role", "title")
        card.body.addWidget(title)
        meta = QLabel("YouTube  \u00b7  12:34  \u00b7  1080p \u00b7 MP4")
        meta.setProperty("role", "muted")
        card.body.addWidget(meta)
        selected = ui_kit.Card(interactive=True)
        selected.set_selected(True)
        selected.body.addWidget(QLabel("Selected card"))
        root.addWidget(_section("Cards", card, selected))

        root.addWidget(
            ui_kit.Banner("FFmpeg was not found. Merging and conversion need it.", "warning", "Open settings")
        )
        root.addWidget(ui_kit.Banner("Saved 3 cookies as a profile.", "success"))
        root.addWidget(ui_kit.Banner("This site needs you to sign in.", "error", "Log in"))
        root.addWidget(ui_kit.Banner("Links are checked automatically as you paste them.", "info"))

        tabs = QTabWidget()
        for name in ("Format", "Audio", "Subtitles", "Files"):
            tabs.addTab(QLabel(f"{name} options"), name)
        root.addWidget(_section("Tabs", tabs))

        # --- Part 2 components -------------------------------------------------
        from ui.toolkit.kit import (
            ChipGroup,
            ElevatedCard,
            Segmented,
            Skeleton,
            Switch,
            TextField,
            WavyProgress,
        )

        root.addWidget(
            _section(
                "Segmented",
                Segmented([("mp4", "MP4"), ("mkv", "MKV"), ("webm", "WebM")], value="mp4"),
                Segmented([("v", "Video", "film"), ("a", "Audio", "music")], value="v"),
            )
        )
        resolution = ChipGroup(exclusive=True)
        for value, label, caption in (
            ("best", "Best", "~148 MB"),
            ("1080", "1080p", "~96 MB"),
            ("720", "720p", "~52 MB"),
            ("480", "480p", "~31 MB"),
        ):
            resolution.addChip(value, label, caption, checked=(value == "1080"))
        resolution.setFixedWidth(430)
        extras = ChipGroup(exclusive=False)
        extras.addChip("subs", "Subtitles", checked=True)
        extras.addChip("thumb", "Thumbnail")
        extras.addChip("chapters", "Chapters")
        extras.setFixedWidth(330)
        root.addWidget(_section("Chips", resolution, extras))
        root.addWidget(_section("Switches", Switch(True), Switch(False), QLabel("Auto-check for updates")))
        folder = TextField("Download folder", text="C:/Users/you/Downloads", icon="folder", clearable=True)
        bad = TextField("Link", text="htp://oops")
        bad.set_error("That doesn't look like a link")
        empty_field = TextField("Search history", icon="search")
        empty_field.set_helper("Press Enter to search")
        for field in (folder, bad, empty_field):
            field.setFixedWidth(300)
        root.addWidget(_section("Text fields", folder, bad, empty_field))
        running = WavyProgress(62)
        done = WavyProgress(100)
        unknown = WavyProgress(indeterminate=True)
        for bar in (running, done, unknown):
            bar.setFixedWidth(220)
        root.addWidget(_section("Wavy progress", running, done, unknown))
        lift = ElevatedCard(interactive=True)
        lift.body.addWidget(QLabel("Elevated card (hover me)"))
        lift.setFixedWidth(230)
        root.addWidget(
            _section(
                "Loading and elevation",
                Skeleton(220, 18),
                Skeleton(120, 18),
                Skeleton(60, 18, 9),
                lift,
            )
        )

        # --- Part 3 surfaces ---------------------------------------------------
        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QListWidgetItem

        from ui.toolkit.kit import BottomSheet, ExpressiveDialog, NavRailDelegate, NavRailList

        rail = NavRailList()
        rail.setFrameShape(rail.Shape.NoFrame)
        rail.setIconSize(QSize(18, 18))
        rail_delegate = NavRailDelegate(rail)
        rail.setItemDelegate(rail_delegate)
        for label, icon_name in (
            ("Download", "download"),
            ("Queue", "list-checks"),
            ("History", "history"),
            ("Settings", "settings"),
        ):
            item = QListWidgetItem(label)
            palette = ui_kit.palette()
            icon = QIcon()
            icon.addPixmap(icons.pixmap(icon_name, palette["muted"], 18, 2), QIcon.Normal)
            icon.addPixmap(icons.pixmap(icon_name, palette["on_container"], 18, 2), QIcon.Selected)
            item.setIcon(icon)
            rail.addItem(item)
        rail_delegate.set_badge(1, 3)
        rail_delegate.set_colors(ui_kit.palette()["accent"], ui_kit.palette()["accent_fg"])
        rail.setCurrentRow(0)
        rail.setFixedSize(200, 200)

        def open_dialog():
            dialog = ExpressiveDialog(self, "Rename file", width=440)
            dialog.body_layout.addWidget(QLineEdit("Sample video title"))
            dialog.add_button("Cancel", role="reject")
            dialog.add_button("Rename", "accent", role="accept", default=True)
            dialog.exec()

        def open_confirm():
            ExpressiveDialog.confirm(
                self, "Remove 3 downloads?", "The files stay on disk.", "Remove", "Keep", destructive=True
            )

        sheet = BottomSheet(self, "Advanced options")
        sheet.body_layout.addWidget(QLabel("Container, codecs, subtitles and more live here."))
        dialog_button = ui_kit.IconPushButton("Open dialog", "square-pen", "tonal")
        dialog_button.clicked.connect(open_dialog)
        confirm_button = ui_kit.IconPushButton("Confirm (danger)", "trash-2", "danger")
        confirm_button.clicked.connect(open_confirm)
        sheet_button = ui_kit.IconPushButton("Open sheet", "panel-right-open", "tonal")
        sheet_button.clicked.connect(sheet.open)
        root.addWidget(_section("Navigation rail", rail))
        root.addWidget(_section("Dialogs and sheets", dialog_button, confirm_button, sheet_button))

        empty = ui_kit.EmptyState("inbox", "Your queue is empty", "Add a link on the Download page.", "Add a link")
        empty.setMinimumHeight(220)
        root.addWidget(_section("Empty state", empty))

        grid = QGridLayout()
        for index, name in enumerate(icons.ICON_NAMES):
            cell = QLabel()
            cell.setPixmap(icons.pixmap(name, ui_kit.palette()["fg"], 20, 3))
            cell.setToolTip(name)
            grid.addWidget(cell, index // 18, index % 18)
        host = QWidget()
        host.setLayout(grid)
        root.addWidget(_section(f"Icons ({len(icons.ICON_NAMES)})", host))
        root.addStretch(1)

        self.toasts = ui_kit.ToastManager(self)


def apply(app: QApplication, name: str) -> None:
    app.setStyleSheet(theme.build_stylesheet(name))
    ui_kit.set_theme(name)


def gallery_main(argv) -> int:
    if "--shots" in argv:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # screenshots need no window
    app = QApplication(argv)
    from ui.toolkit.kit import ButtonEffects, install_menu_style

    ButtonEffects.install(app)
    install_menu_style(app)
    window = Gallery()
    apply(app, "light")
    window.show()
    if "--shots" in argv:
        out = Path(argv[argv.index("--shots") + 1])
        out.mkdir(parents=True, exist_ok=True)
        for name in ("light", "dark"):
            apply(app, name)
            window.toasts.dismiss_all()
            window.toasts.show("Download complete: Sample video title", "success", "Open folder", duration_ms=60000)
            window.toasts.show("Couldn't reach the site. Check your connection.", "error", "Retry", duration_ms=60000)
            deadline = time.monotonic() + 0.4
            while time.monotonic() < deadline:  # let the fade-in finish
                app.processEvents()
            window.grab().save(str(out / f"gallery-{name}.png"))
        return 0
    return app.exec()
