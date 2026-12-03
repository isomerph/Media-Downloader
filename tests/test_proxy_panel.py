"""The proxy box: one proxy behaves as before, a list feeds the pool."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "ui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from PySide6.QtWidgets import QApplication  # noqa: E402

from panels import OptionsPanel  # noqa: E402


class ProxyBoxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = OptionsPanel()

    def test_one_proxy_is_passed_through_untouched(self):
        for text in ("http://h:8080", "myhost:3128", ""):
            self.panel.proxy_edit.setText(text)
            self.assertEqual(self.panel.proxy(), text)

    def test_a_list_gives_the_first_usable_proxy_to_code_that_takes_one(self):
        self.panel.proxy_edit.setText("junk http://a:1, socks5://b:2")
        self.assertEqual(self.panel.proxy(), "http://a:1")
        self.assertEqual(self.panel.proxy_list(), ["http://a:1", "socks5://b:2"])

    def test_a_list_with_nothing_usable_does_not_crash(self):
        self.panel.proxy_edit.setText("junk more-junk")
        self.assertEqual(self.panel.proxy(), "junk")
        self.assertEqual(self.panel.proxy_list(), [])


if __name__ == "__main__":
    unittest.main()
