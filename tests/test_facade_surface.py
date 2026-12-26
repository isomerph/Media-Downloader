"""Re-export facades have an explicit __all__ whose every name resolves; no file-wide F401 switch-off remains (E6)."""

import importlib
import re
import unittest
from pathlib import Path

import _testkit  # noqa: F401

SRC = Path(__file__).resolve().parent.parent / "src"
FACADES = (
    "ui.main",
    "ui.queue_view.lists",
    "ui.queue_view.lists_queue",
    "ui.window.main_parts",
    "ui.toolkit.kit",
    "ui.dialogs.dialogs_basic",
    "ui.dialogs.dialogs",
    "core.processing.media",
)


class FacadeTests(unittest.TestCase):
    def test_every_exported_name_exists_and_is_listed_once(self):
        for name in FACADES:
            module = importlib.import_module(name)
            listed = getattr(module, "__all__", None)
            self.assertTrue(listed, f"{name} has no __all__")
            self.assertEqual(len(listed), len(set(listed)), f"{name}: a name is listed twice")
            missing = [n for n in listed if not hasattr(module, n)]
            self.assertEqual(missing, [], f"{name}: __all__ names that do not exist")

    def test_no_file_wide_switch_off_of_the_unused_import_check(self):
        offenders = [
            str(p.relative_to(SRC))
            for p in SRC.rglob("*.py")
            if re.search(r"^#\s*ruff:\s*noqa:\s*F401", p.read_text(encoding="utf-8"), re.M)
        ]
        self.assertEqual(offenders, [])

    def test_names_that_moved_out_of_core_utils_still_resolve(self):
        from core import utils

        for name in utils._MOVED:
            self.assertTrue(hasattr(utils, name), name)


if __name__ == "__main__":
    unittest.main()
