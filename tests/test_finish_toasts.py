"""U9: a finished download offers Open file / Show in folder; several in a row become one message."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from main_patch import main_patch

app = QApplication.instance() or QApplication([])


class FinishToastTests(unittest.TestCase):
    def setUp(self):
        from ui import main

        for p in (
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.win = main.DownloaderWindow()
        self.addCleanup(self.win.close)
        self.win.resize(1100, 720)
        self.win.show()
        self.win._toasts.dismiss_all()
        for n in (1, 2, 3):
            self.win.queue_manager.queue_items[f"i{n}"] = {
                "id": f"i{n}",
                "title": f"Clip {n}",
                "file_path": f"/tmp/clip{n}.mp4",
            }

    def test_single_finish_has_both_buttons_and_they_work(self):
        with patch("core.utils.open_file") as opened, patch("core.utils.reveal_file") as revealed:
            self.win._on_item_finished("i1")
            self.assertEqual(len(self.win._toasts.toasts), 1)
            toast = self.win._toasts.toasts[0]
            self.assertIn("Clip 1", toast.text_label.text())
            self.assertEqual(toast.action_button.text(), "Show in folder")
            self.assertEqual(toast.extra_button.text(), "Open file")
            toast.extra_button.click()
            opened.assert_called_once_with("/tmp/clip1.mp4")
            self.assertEqual(len(self.win._toasts.toasts), 0)  # acting on it dismisses it
            self.win._finish_group = None  # a later, separate finish
            self.win._on_item_finished("i2")
            self.win._toasts.toasts[0].action_button.click()
            revealed.assert_called_once_with("/tmp/clip2.mp4")

    def test_quick_finishes_group_into_one_toast(self):
        self.win._on_item_finished("i1")
        self.win._on_item_finished("i2")
        self.win._on_item_finished("i3")
        self.assertEqual(len(self.win._toasts.toasts), 1)
        toast = self.win._toasts.toasts[0]
        self.assertEqual(toast.text_label.text(), "3 downloads finished")
        self.assertEqual(toast.action_button.text(), "Show in Queue")

    def test_group_closes_after_the_window_of_time(self):
        self.win.FINISH_GROUP_SECONDS = 0.0
        self.win._on_item_finished("i1")
        self.win._on_item_finished("i2")
        self.assertIn("Clip 2", self.win._toasts.toasts[-1].text_label.text())

    def test_hidden_window_does_not_build_a_toast(self):
        self.win.hide()
        self.win._on_item_finished("i1")
        self.assertEqual(len(self.win._toasts.toasts), 0)

    def test_the_generic_toast_is_skipped_for_completions_when_visible(self):
        self.win._show_notification("Download Complete", "Clip 1", True)
        self.assertEqual(len(self.win._toasts.toasts), 0)


if __name__ == "__main__":
    unittest.main()
