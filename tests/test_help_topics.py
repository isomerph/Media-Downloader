"""U17: help text for rarely understood settings, with a matching section in the user guide."""

import re
import sys
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core import help_topics

app = QApplication.instance() or QApplication([])
GUIDE = Path(__file__).resolve().parent.parent / "docs" / "USAGE.md"


class HelpTopicTests(unittest.TestCase):
    def test_every_topic_has_a_sentence_and_a_guide_section(self):
        headings = {
            help_topics.slug(m.group(1)) for m in re.finditer(r"^#{2,4} (.+)$", GUIDE.read_text(encoding="utf-8"), re.M)
        }
        for topic, (text, heading) in help_topics.TOPICS.items():
            self.assertGreater(len(text), 20, topic)
            self.assertIn(help_topics.slug(heading), headings, topic)
            self.assertTrue(help_topics.url(topic).endswith("#" + help_topics.slug(heading)))

    def test_help_button_names_itself_and_opens_the_guide(self):
        from unittest.mock import patch

        from ui.toolkit import kit as ui_kit

        button = ui_kit.help_button("site_limit")
        self.addCleanup(button.deleteLater)
        self.assertIn("one website", button.accessibleName())
        with patch("PySide6.QtGui.QDesktopServices.openUrl") as opened:
            button.click()
        self.assertIn("#site-limit", opened.call_args.args[0].toString())

    def test_options_and_queue_controls_carry_help_buttons(self):
        from unittest.mock import patch

        from main_patch import main_patch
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
        win = main.DownloaderWindow()
        self.addCleanup(win.close)
        win._show_page("settings")
        for row in range(win.settings_tabs.count()):
            win.settings_tabs.setCurrentIndex(row)  # some pages are built when first opened
        names = {b.objectName() for root in (win, win.options_panel) for b in root.findChildren(type(ui_button(win)))}
        for topic in (
            "parallel",
            "site_limit",
            "speed_limit",
            "request_pacing",
            "proxy_rotation",
            "file_connections",
            "sponsorblock",
            "cookie_profile",
            "filename_format",
        ):
            self.assertIn("helpButton_" + topic, names)
        menu_texts = [
            a.text() for m in win.menuBar().findChildren(type(win.menuBar().addMenu("x"))) for a in m.actions()
        ]
        self.assertIn("Replay the first-run tour", menu_texts)


def ui_button(win):
    from ui.toolkit import kit as ui_kit

    return ui_kit.help_button("parallel")


class GuideLinkTests(unittest.TestCase):
    def test_a_packaged_release_links_to_its_own_tag_and_source_runs_link_to_main(self):
        from unittest import mock

        from core import help_topics
        from core.constants import __version__

        self.assertIn("/blob/main/", help_topics.guide_url())
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertIn(f"/blob/v{__version__}/", help_topics.guide_url())
            self.assertTrue(help_topics.url("parallel").startswith(help_topics.guide_url() + "#"))


if __name__ == "__main__":
    unittest.main()
