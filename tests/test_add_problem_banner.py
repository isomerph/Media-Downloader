"""Add-page errors appear as an inline banner, not a modal dialog."""

import unittest
from unittest import mock

import _testkit  # noqa: F401  (must be first)
from ui.window.controllers.enqueue import EnqueueController


class AddProblem(unittest.TestCase):
    def test_banner_and_focus(self):
        window = mock.MagicMock()
        EnqueueController(window)._add_problem("Can't use that folder: denied")
        window._show_banner.assert_called_once_with("add_problem", "error", "Can't use that folder: denied")
        window.folder_edit.setFocus.assert_called_once()


if __name__ == "__main__":
    unittest.main()
