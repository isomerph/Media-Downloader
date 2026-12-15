"""Small inherited items traced and pinned: M04, D09, UP01, UP02."""

import unittest

import _testkit  # noqa: F401
from core.downloads.format_selection import audio_label
from core.processing.media_probe import _safe_int
from core.utils import parse_version


class TraceTests(unittest.TestCase):
    def test_m04_probe_sizes_that_are_not_numbers_become_zero(self):
        for value in ("N/A", "", None, "12abc", [], {}):
            self.assertEqual(_safe_int(value), 0, value)
        self.assertEqual(_safe_int("1234"), 1234)

    def test_d09_lossless_audio_has_no_made_up_bitrate(self):
        self.assertEqual(audio_label({"ext": "flac"}), "Lossless (flac)")
        self.assertEqual(audio_label({"ext": "wav", "abr": 0}), "Lossless (wav)")
        self.assertEqual(audio_label({"ext": "m4a", "abr": 128.4}), "128 kbps (m4a)")
        self.assertEqual(audio_label({"ext": "m4a"}), "Unknown bitrate (m4a)")

    def test_up01_versions_are_compared_as_numbers(self):
        self.assertGreater(parse_version("2026.10.2"), parse_version("2026.9.30"))
        self.assertEqual(parse_version("2026.08.19"), parse_version("2026.8.19"))
        self.assertGreater(parse_version("v0.1.10"), parse_version("0.1.9"))


class DropSignalTests(unittest.TestCase):
    def test_dropping_links_on_the_box_emits_urls_dropped(self):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
        from PySide6.QtGui import QDropEvent
        from PySide6.QtWidgets import QApplication

        from ui.toolkit.kit_input import UrlDropTextEdit

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        box = UrlDropTextEdit()
        seen = []
        box.urls_dropped.connect(seen.append)
        mime = QMimeData()
        mime.setUrls([QUrl("https://a.test/v1")])
        event = QDropEvent(QPointF(QPoint(1, 1)), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        box.dropEvent(event)
        self.assertEqual(seen, [["https://a.test/v1"]])
        self.assertIn("https://a.test/v1", box.toPlainText())
        box.deleteLater()


if __name__ == "__main__":
    unittest.main()
