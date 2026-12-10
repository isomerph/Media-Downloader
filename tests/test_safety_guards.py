"""Guards for the bug classes the audits kept finding, plus tests of core/safe.py.

* junk / NaN / infinity / huge numbers must not crash number reading,
* ``str.isdigit()`` accepts characters like "²" that ``int()`` rejects, so it must be paired with ``isascii()``,
* message boxes built from untrusted text must not render it as rich text (the count may only go down).
"""

import ast
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from core.safe import ascii_digits, clamp_pct, finite_float, non_negative_int, safe_int  # noqa: E402

JUNK = [None, "", "abc", "nan", "inf", "-inf", float("nan"), float("inf"), -float("inf"), "²", "٣", [], {}, object()]


class SafeHelperTests(unittest.TestCase):
    def test_finite_float_keeps_a_real_zero_and_rejects_junk(self):
        self.assertEqual(finite_float(0, 5.0), 0.0)
        self.assertEqual(finite_float("2.5"), 2.5)
        for junk in [None, "", "abc", "nan", "inf", "-inf", float("nan"), float("inf"), [], {}, object()]:
            self.assertEqual(finite_float(junk, 7.0), 7.0, repr(junk))
        self.assertEqual(finite_float("9" * 400, 7.0), 7.0)  # overflows to infinity

    def test_clamp_pct_is_always_between_0_and_100(self):
        for junk in JUNK + [-5, 250, "42", 12.5]:
            value = clamp_pct(junk)
            self.assertTrue(0.0 <= value <= 100.0, repr(junk))
        self.assertEqual(clamp_pct(float("nan")), 0.0)
        self.assertEqual(clamp_pct(250), 100.0)

    def test_safe_int_never_raises_and_keeps_zero(self):
        for junk in JUNK:
            self.assertIsInstance(safe_int(junk, 3), int, repr(junk))
        self.assertEqual(safe_int(0, 9), 0)
        self.assertEqual(safe_int("²", 9), 9)
        self.assertEqual(safe_int("12"), 12)
        self.assertEqual(safe_int("1.9"), 1)
        self.assertEqual(safe_int(-4, minimum=0), 0)
        self.assertEqual(safe_int(10**40, maximum=100), 100)
        self.assertEqual(safe_int("9" * 5000, 4), 4)  # beyond Python's digit limit: the default

    def test_non_negative_int_and_ascii_digits(self):
        self.assertEqual(non_negative_int("-5"), 0)
        self.assertEqual(non_negative_int(None), 0)
        self.assertTrue(ascii_digits("0123"))
        for text in ("", "²", "٣", "1 2", "-1"):
            self.assertFalse(ascii_digits(text), repr(text))


def _python_files():
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" not in path.parts:
            yield path


class SourceGuardTests(unittest.TestCase):
    def test_isdigit_is_always_paired_with_isascii(self):
        bad = []
        for path in _python_files():
            lines = path.read_text(encoding="utf-8").splitlines()
            tree = ast.parse("\n".join(lines))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "isdigit":
                    if "isascii" not in lines[node.lineno - 1] and "ascii_digits" not in lines[node.lineno - 1]:
                        bad.append(f"{path.relative_to(SRC)}:{node.lineno}")
        self.assertEqual(
            bad, [], "str.isdigit() accepts characters int() rejects; add .isascii() or use ascii_digits()"
        )

    # Static QMessageBox.question/warning/information/critical calls whose text is built at run time render it as
    # rich text. New code should use ui/queue_view/lists._confirm_plain or a QMessageBox with setTextFormat(Qt.PlainText).
    # This number may only go down; lower it when call sites are converted.
    DYNAMIC_STATIC_MESSAGE_BOXES = 187

    def test_dynamic_message_box_count_does_not_grow(self):
        count = 0
        for path in _python_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("question", "warning", "information", "critical")
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "QMessageBox"
                    and len(node.args) >= 3
                    and not isinstance(node.args[2], ast.Constant)
                ):
                    count += 1
        self.assertLessEqual(
            count,
            self.DYNAMIC_STATIC_MESSAGE_BOXES,
            f"{count} dynamic-text message boxes; new ones should show text literally",
        )

    def test_lazily_loaded_modules_are_listed_for_the_installer(self):
        """core.utils loads its split-out modules by name, which PyInstaller cannot follow."""
        import core.utils as utils

        spec = (SRC.parent / "packaging" / "build.spec").read_text(encoding="utf-8")
        missing = sorted({m for m in utils._MOVED.values() if f'"{m}"' not in spec})
        self.assertEqual(missing, [], "add these to hiddenimports in packaging/build.spec")


if __name__ == "__main__":
    unittest.main()
