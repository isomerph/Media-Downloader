"""Every interactive control in the main window and the main dialogs has a name a screen reader can announce."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from main_patch import main_patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget  # noqa: E402

from ui.toolkit import kit  # noqa: E402

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(kit.build_stylesheet("light"))
    kit.set_theme("light")


def describe(widget):
    return f"{type(widget).__name__}(object={widget.objectName()!r}, tip={widget.toolTip()!r}, parent={type(widget.parentWidget()).__name__})"


class NamingRulesTests(unittest.TestCase):
    def test_button_text_buddy_placeholder_and_tooltip_become_names(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        button = QPushButton("&Save")
        icon_only = QPushButton("")
        icon_only.setToolTip("Open folder")
        label, field = QLabel("Folder:"), QLineEdit()
        label.setBuddy(field)
        hint = QLineEdit()
        hint.setPlaceholderText("Paste links here")
        silent = QLineEdit()
        for w in (button, icon_only, label, field, hint, silent):
            layout.addWidget(w)
        left = kit.audit_accessibility(host)
        self.assertEqual(button.accessibleName(), "Save")
        self.assertEqual(icon_only.accessibleName(), "Open folder")
        self.assertEqual(field.accessibleName(), "Folder")
        self.assertEqual(hint.accessibleName(), "Paste links here")
        self.assertEqual(left, [silent])

    def test_existing_names_are_kept_and_the_namer_runs_once_per_window(self):
        host = QWidget()
        button = QPushButton("Go", host)
        button.setAccessibleName("Start now")
        kit.audit_accessibility(host)
        self.assertEqual(button.accessibleName(), "Start now")
        kit.install_accessibility_namer(app)
        kit.install_accessibility_namer(app)
        late = QWidget()
        QPushButton("Later", late)
        late.show()
        self.assertTrue(late.property("_a11y_done"))
        late.close()


class GridLabelTests(unittest.TestCase):
    def test_a_field_is_named_after_the_label_beside_it(self):
        from PySide6.QtWidgets import QComboBox, QGridLayout, QSpinBox

        host = QWidget()
        grid = QGridLayout(host)
        grid.addWidget(QLabel("Retries:"), 0, 0)
        spin = QSpinBox()
        grid.addWidget(spin, 0, 1)
        grid.addWidget(QLabel("&Format"), 1, 0)
        combo = QComboBox()
        grid.addWidget(combo, 1, 1)
        named = QLineEdit()
        named.setAccessibleName("Keep me")
        grid.addWidget(QLabel("Other:"), 2, 0)
        grid.addWidget(named, 2, 1)
        hint = QLineEdit()
        hint.setPlaceholderText("Archive file path")
        grid.addWidget(hint, 3, 0, 1, 2)
        from ui.toolkit.accessibility import name_controls_from_labels

        count = name_controls_from_labels(host)
        self.assertEqual(spin.accessibleName(), "Retries")
        self.assertEqual(combo.accessibleName(), "Format")
        self.assertEqual(named.accessibleName(), "Keep me")
        self.assertEqual(hint.accessibleName(), "Archive file path")
        self.assertEqual(count, 3)

    def test_the_options_panel_and_history_page_have_no_unnamed_form_controls(self):
        from PySide6.QtWidgets import QAbstractSpinBox, QComboBox

        from ui.pages.options_panel import OptionsPanel
        from ui.queue_view.lists_history import HistoryWidget

        for page in (OptionsPanel(), HistoryWidget()):
            missing = []
            for w in page.findChildren(QWidget):
                if isinstance(w, QComboBox | QAbstractSpinBox | QLineEdit) and not (w.accessibleName() or "").strip():
                    if w.objectName() == "qt_spinbox_lineedit" or isinstance(
                        w.parentWidget(), QAbstractSpinBox | QComboBox
                    ):
                        continue
                    if isinstance(w.parentWidget(), QLineEdit):
                        continue
                    missing.append(describe(w))
            self.assertEqual(missing, [], type(page).__name__)
            page.deleteLater()


class MainWindowAccessibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

        from ui import main

        kit.ButtonEffects.install(app)
        kit.install_menu_style(app)
        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    maxDiff = None

    def test_every_control_in_the_main_window_has_a_name(self):
        left = kit.audit_accessibility(self.win)
        self.assertEqual([describe(w) for w in left], [])

    def test_queues_dialog_controls_have_names(self):
        from ui.dialogs import dialogs

        dlg = (
            dialogs.QueuesDialog({"Default": {}}, self.win)
            if "parent" not in dialogs.QueuesDialog.__init__.__code__.co_varnames
            else dialogs.QueuesDialog({"Default": {}}, parent=self.win)
        )
        left = kit.audit_accessibility(dlg)
        self.assertEqual([describe(w) for w in left], [])


if __name__ == "__main__":
    unittest.main()
