"""
Phase 3 UI tests for the Download page: sticky bar, link cards,
thumbnail plumbing, and selection/format-summary wiring.
"""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

import ui_kit
from link_card import LinkCard


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


_FAKE_RESULT = {
    "valid": True, "is_playlist": False,
    "info": {"title": "A test video", "uploader": "The channel", "duration_string": "3:14",
             "thumbnail": "https://example.test/thumb.jpg"},
    "resolutions": [1080, 720], "audio_formats": [], "like_count": 12, "upload_date": "20250101",
    "video_id": "abc", "website": "YouTube",
    "formats": [],
}


class LinkCardTests(unittest.TestCase):
    def test_starts_in_checking_state(self):
        card = LinkCard("https://example.test/v")
        self.assertEqual(card.title_label.text(), "Checking link...")
        self.assertFalse(card.change_btn.isVisible())
        self.assertFalse(card.format_label.isVisible())
        card.deleteLater()

    def test_set_result_populates_title_meta_and_format(self):
        card = LinkCard("https://example.test/v")
        card.set_result(_FAKE_RESULT, "1080p \u2022 MP4")
        self.assertEqual(card.title_label.text(), "A test video")
        self.assertIn("3:14", card.meta_label.text())
        self.assertIn("The channel", card.meta_label.text())
        self.assertIn("YouTube", card.meta_label.text())
        self.assertEqual(card.format_label.text(), "1080p \u2022 MP4")
        card.deleteLater()

    def test_set_result_error_path(self):
        card = LinkCard("https://example.test/v")
        card.set_result({"valid": False, "error": "No extractor found"})
        self.assertIn("Could not read", card.title_label.text())
        self.assertIn("No extractor", card.meta_label.text())
        self.assertFalse(card.change_btn.isVisible())
        card.deleteLater()

    def test_playlist_result_shows_count_in_meta(self):
        playlist_result = {
            "valid": True, "is_playlist": True,
            "playlist_count": 40, "info": {"title": "Sample playlist"},
            "website": "YouTube", "formats": [],
        }
        card = LinkCard("https://example.test/playlist")
        card.set_result(playlist_result, "")
        self.assertIn("40", card.meta_label.text())
        card.deleteLater()

    def test_clicked_signal_emits_url(self):
        card = LinkCard("https://example.test/v")
        card.resize(400, 120)
        received = []
        card.clicked.connect(received.append)
        from PySide6.QtTest import QTest
        from PySide6.QtCore import QPoint
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(received, ["https://example.test/v"])
        card.deleteLater()

    def test_set_selected_flips_property(self):
        card = LinkCard("https://example.test/v")
        card.set_selected(True)
        self.assertTrue(card.property("selected"))
        card.set_selected(False)
        self.assertFalse(card.property("selected"))
        card.deleteLater()

    def test_set_thumbnail_falls_back_to_placeholder_on_null(self):
        from PySide6.QtGui import QPixmap
        card = LinkCard("https://example.test/v")
        card.set_thumbnail(QPixmap())  # null pixmap
        self.assertFalse(card.thumbnail.pixmap().isNull())
        card.deleteLater()


class _QuietWindow:
    @classmethod
    def build(cls):
        patcher = patch("history_widget.save_history", return_value=True)
        patcher.start()
        cls._patcher = patcher

        import main

        class _Quiet(main.DownloaderWindow):
            def _startup_dependency_check(self): pass
            def _check_saved_queue_state(self): pass
            def _maybe_auto_check_ytdlp_update(self): pass
            def _maybe_auto_check_app_update(self): pass

        return _Quiet()


class StickyBarTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_download_button_lives_in_the_sticky_bar(self):
        sticky = self.window.findChild(type(self.window.private_mode_check).__mro__[0], "downloadStickyBar")
        # The sticky bar and download button share the page's non-scroll
        # vertical column; the button's ancestor chain must contain a
        # widget with objectName "downloadStickyBar".
        parent = self.window.add_all_btn.parent()
        found_sticky = False
        while parent is not None:
            if parent.objectName() == "downloadStickyBar":
                found_sticky = True
                break
            parent = parent.parent()
        self.assertTrue(found_sticky, "download button is not inside the sticky bar")

    def test_private_checkbox_is_in_the_sticky_bar(self):
        parent = self.window.private_mode_check.parent()
        found_sticky = False
        while parent is not None:
            if parent.objectName() == "downloadStickyBar":
                found_sticky = True
                break
            parent = parent.parent()
        self.assertTrue(found_sticky, "private checkbox is not inside the sticky bar")

    def test_sticky_bar_sits_outside_the_scroll_area(self):
        # The scroll area should not be an ancestor of the sticky bar's
        # contents - that is the whole point of "sticky".
        parent = self.window.add_all_btn.parent()
        while parent is not None:
            self.assertNotEqual(parent.__class__.__name__, "QScrollArea",
                                "download button is inside a scroll area - it can scroll off")
            parent = parent.parent()


class LinkCardsIntegrationTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def _add_link(self, url: str, result=_FAKE_RESULT):
        # Patch run_in_background so check_link_status resolves synchronously.
        def run_now(fn, *args, on_done=None, on_error=None, **kwargs):
            on_done(result)

        with patch("main.run_in_background", side_effect=run_now):
            self.window.url_text.setPlainText(url)
            self.window._scan_urls()

    def test_adding_a_link_creates_a_card(self):
        self._add_link("https://example.test/a")
        self.assertIn("https://example.test/a", self.window._link_cards)
        card = self.window._link_cards["https://example.test/a"]
        self.assertEqual(card.title_label.text(), "A test video")

    def test_removing_a_link_removes_its_card(self):
        self._add_link("https://example.test/a")
        self.assertIn("https://example.test/a", self.window._link_cards)
        self.window.url_text.setPlainText("")
        self.window._scan_urls()
        self.assertNotIn("https://example.test/a", self.window._link_cards)

    def test_first_card_is_auto_selected(self):
        self._add_link("https://example.test/a")
        self.assertEqual(self.window._selected_url, "https://example.test/a")

    def test_clicking_a_card_selects_it(self):
        self._add_link("https://example.test/a\nhttps://example.test/b")
        self.window._on_card_clicked("https://example.test/b")
        self.assertEqual(self.window._selected_url, "https://example.test/b")
        for url, card in self.window._link_cards.items():
            self.assertEqual(
                bool(card.property("selected")),
                url == "https://example.test/b",
            )

    def test_url_tools_overflow_menu_exists(self):
        self.assertTrue(hasattr(self.window, "_url_tools_btn"))
        menu = self.window._url_tools_btn.menu()
        self.assertIsNotNone(menu)
        labels = [action.text() for action in menu.actions() if action.text()]
        self.assertIn("Clean URL List", labels)
        self.assertIn("Preview / Normalize...", labels)
        self.assertIn("URL Allow/Block Rules...", labels)
        self.assertIn("Clear all links", labels)

    def test_format_summary_reflects_selected_card(self):
        self._add_link("https://example.test/a")
        self.assertIn("Selected:", self.window._format_summary_label.text())

    def test_download_button_enables_when_links_valid(self):
        self._add_link("https://example.test/a")
        self.assertTrue(self.window.add_all_btn.isEnabled())
        self.assertIn("1", self.window.add_all_btn.text())

class HiDpiThumbnailTests(unittest.TestCase):
    """Regression: on a 2x display, the card's canvas was built at
    DPR=1 but the scaled source pixmap carried DPR=2, so Qt drew it at
    half size in the top-left corner. The tests below force a DPR via
    the card's _device_pixel_ratio hook so they run identically on a
    1x headless CI."""

    def _card_at_dpr(self, dpr: float) -> LinkCard:
        card = LinkCard("https://example.test/v")
        card._device_pixel_ratio = lambda: dpr
        return card

    @staticmethod
    def _solid(w: int, h: int, color: str = "#FF0000") -> QPixmap:
        pm = QPixmap(w, h)
        pm.fill(QColor(color))
        return pm

    def test_1x_display_renders_at_logical_size(self):
        card = self._card_at_dpr(1.0)
        card.set_thumbnail(self._solid(320, 180))
        pm = card.thumbnail.pixmap()
        self.assertEqual(pm.width(), 160)
        self.assertEqual(pm.height(), 90)
        self.assertAlmostEqual(pm.devicePixelRatio(), 1.0, places=3)
        card.deleteLater()

    def test_2x_display_renders_at_physical_size_with_matching_dpr(self):
        card = self._card_at_dpr(2.0)
        card.set_thumbnail(self._solid(320, 180))
        pm = card.thumbnail.pixmap()
        # Physical size = logical * DPR.
        self.assertEqual(pm.width(), 320)
        self.assertEqual(pm.height(), 180)
        # DPR tag matches, so the label still displays it at 160x90
        # logical - and it fills the whole label.
        self.assertAlmostEqual(pm.devicePixelRatio(), 2.0, places=3)
        self.assertAlmostEqual(pm.width() / pm.devicePixelRatio(), 160.0, places=3)
        self.assertAlmostEqual(pm.height() / pm.devicePixelRatio(), 90.0, places=3)
        card.deleteLater()

    def test_source_dpr_does_not_halve_the_output(self):
        # A source pixmap that already carries a DPR (from a cached
        # render on a different screen, say) must not make the output
        # come out at half size. This is what the original code hit.
        card = self._card_at_dpr(2.0)
        source = self._solid(320, 180)
        source.setDevicePixelRatio(2.0)
        card.set_thumbnail(source)
        pm = card.thumbnail.pixmap()
        self.assertEqual(pm.width(), 320)
        self.assertEqual(pm.height(), 180)
        card.deleteLater()

    def test_square_source_is_letterboxed_within_physical_canvas(self):
        # Aspect-ratio preservation + centering both operate in
        # physical space here, so a square source in a 16:9 slot
        # should leave transparent bars on the left/right of the
        # *physical* canvas, not its top/bottom.
        card = self._card_at_dpr(2.0)
        card.set_thumbnail(self._solid(640, 640))
        pm = card.thumbnail.pixmap()
        self.assertEqual(pm.width(), 320)
        self.assertEqual(pm.height(), 180)
        image = pm.toImage()
        # Horizontal center line: edges transparent, middle opaque.
        self.assertEqual(image.pixelColor(0, 90).alpha(), 0)
        self.assertEqual(image.pixelColor(319, 90).alpha(), 0)
        self.assertGreater(image.pixelColor(160, 90).alpha(), 200)
        card.deleteLater()

    def test_placeholder_matches_target_dpr(self):
        card = self._card_at_dpr(2.0)
        card.set_thumbnail(QPixmap())  # null -> placeholder
        pm = card.thumbnail.pixmap()
        self.assertEqual(pm.width(), 320)
        self.assertEqual(pm.height(), 180)
        self.assertAlmostEqual(pm.devicePixelRatio(), 2.0, places=3)
        card.deleteLater()

class ThumbnailProxyTests(unittest.TestCase):
    """Regression: the thumbnail fetch used to bypass the panel proxy
    entirely. The fetch is a staticmethod-turned-method so it can read
    self.options_panel.proxy(); this asserts it actually does."""

    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_thumbnail_fetch_uses_panel_proxy(self):
        self.window.options_panel.proxy_edit.setText("http://p.example:8080")
        seen = {}
        class FakeOpener:
            def open(self, request, timeout=None):
                seen["url"] = request.full_url
                raise RuntimeError("no net")
        with patch("utils.build_proxy_opener", return_value=FakeOpener()) as build:
            self.window._fetch_thumbnail_bytes("https://cdn.test/t.jpg")
        build.assert_called_once_with("http://p.example:8080")
        self.assertEqual(seen.get("url"), "https://cdn.test/t.jpg")

    def test_thumbnail_fetch_rejects_file_scheme(self):
        with patch("utils.build_proxy_opener") as build:
            result = self.window._fetch_thumbnail_bytes("file:///etc/passwd")
        self.assertIsNone(result)
        build.assert_not_called()

    def test_thumbnail_fetch_rejects_ftp_scheme(self):
        with patch("utils.build_proxy_opener") as build:
            result = self.window._fetch_thumbnail_bytes("ftp://cdn.test/t.jpg")
        self.assertIsNone(result)
        build.assert_not_called()

    def test_thumbnail_fetch_accepts_http_and_https(self):
        for scheme in ("http", "https"):
            with self.subTest(scheme=scheme):
                class FakeOpener:
                    def open(self, request, timeout=None):
                        class _Resp:
                            def read(self, n): return b"fake"
                            def __enter__(self): return self
                            def __exit__(self, *a): return False
                        return _Resp()
                with patch("utils.build_proxy_opener", return_value=FakeOpener()):
                    self.assertEqual(
                        self.window._fetch_thumbnail_bytes(f"{scheme}://cdn.test/t.jpg"),
                        b"fake",
                    )

if __name__ == "__main__":
    unittest.main()