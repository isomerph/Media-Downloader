"""UI-7 qualification: every page builds and shows under each colour preset, density, text size and window width.

Checks that nothing raises, the top bar names the page, and no page needs more width than a narrow window offers
(a horizontal scrollbar would appear). Contrast per preset is covered by test_theme_contrast."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401  (makes Qt headless)
from main_patch import main_patch

app = QApplication.instance() or QApplication([])

PAGES = ("download", "queue", "history", "torrents", "feeds", "tools", "settings")
NARROW, WIDE = 760, 1200


class UiMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()
        cls.win.show()
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        cls.win.close()
        for p in cls.patchers:
            p.stop()

    def _apply(self, preset, density, scale):
        from core.theme import presets

        w = self.win
        w.settings.update(accent_source="preset", theme_preset=preset, ui_density=density, ui_font_scale=scale)
        w.dark_mode = presets.get_preset(preset)["mode"] == "dark"
        w.appearance.refresh_palettes()
        w._apply_theme(w.dark_mode)

    def test_every_page_under_every_setting(self):
        from core.theme import presets

        problems = []
        for preset in presets.PRESETS:
            for density in ("comfortable", "compact"):
                for scale in (100, 130):
                    self._apply(preset, density, scale)
                    for width in (WIDE, NARROW):
                        self.win.resize(width, 760)
                        for name in PAGES:
                            self.win._show_page(name)
                            app.processEvents()
                            tag = f"{preset}/{density}/{scale}%/{width}px/{name}"
                            if not self.win.topbar_context_label.text():
                                problems.append(f"{tag}: top bar has no page name")
                            page = self.win.pages.currentWidget()
                            if width == NARROW and page is not None and page.minimumSizeHint().width() > width:
                                problems.append(f"{tag}: page needs {page.minimumSizeHint().width()}px")
        self.assertEqual(problems[:20], [], f"{len(problems)} problems")


if __name__ == "__main__":
    unittest.main()
