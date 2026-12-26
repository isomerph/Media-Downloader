"""CI runs every test file with ``unittest`` (tests/run_suite.py). A file written for pytest only imports fine on a
developer machine that has pytest, then fails in CI or collects zero tests. This keeps every file runnable by the
canonical runner."""

import ast
import unittest
from pathlib import Path

import _testkit  # noqa: F401

TESTS = Path(__file__).resolve().parent
FILES = sorted(p for p in TESTS.glob("test_*.py") if p.name != "test_support.py")


def uses_pytest(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "pytest" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "pytest":
            return True
    return False


def has_unittest_cases(tree: ast.AST) -> bool:
    """A TestCase subclass (directly, or through another class in the file) with at least one ``test_`` method."""
    classes = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}

    def is_case(cls: ast.ClassDef, seen: frozenset[str] = frozenset()) -> bool:
        for base in cls.bases:
            name = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", "")
            if name in ("TestCase", "IsolatedAsyncioTestCase"):
                return True
            if name in classes and name not in seen and is_case(classes[name], seen | {cls.name}):
                return True
        return False

    return any(
        is_case(c) and any(isinstance(f, ast.FunctionDef) and f.name.startswith("test") for f in c.body)
        for c in classes.values()
    )


class SuiteContractTests(unittest.TestCase):
    def test_no_test_file_needs_pytest(self):
        bad = [p.name for p in FILES if uses_pytest(ast.parse(p.read_text("utf-8")))]
        self.assertEqual(bad, [], "write these as unittest.TestCase classes; CI does not install pytest")

    def test_every_test_file_has_unittest_tests(self):
        bad = [p.name for p in FILES if not has_unittest_cases(ast.parse(p.read_text("utf-8")))]
        self.assertEqual(bad, [], "these files would collect zero tests under unittest")

    def test_the_detectors_can_fail(self):
        self.assertTrue(uses_pytest(ast.parse("import pytest\n")))
        self.assertTrue(uses_pytest(ast.parse("from pytest import raises\n")))
        self.assertFalse(uses_pytest(ast.parse("import unittest\n")))
        pytest_style = "class TestX:\n    def test_a(self):\n        pass\n\ndef test_b():\n    pass\n"
        self.assertFalse(has_unittest_cases(ast.parse(pytest_style)))
        ok = (
            "import unittest\nclass A(unittest.TestCase):\n    def test_a(self):\n        pass\nclass B(A):\n    pass\n"
        )
        self.assertTrue(has_unittest_cases(ast.parse(ok)))


if __name__ == "__main__":
    unittest.main()
