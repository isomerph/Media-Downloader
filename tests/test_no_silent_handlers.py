"""A broad ``except`` that only says ``pass`` hides real failures (R07). It must call ``suppressed.note()`` so the
failure is counted, or catch a narrow exception type. Comments do not count as handling."""

import ast
import unittest
from pathlib import Path

import _testkit  # noqa: F401

SRC = Path(__file__).resolve().parent.parent / "src"
BROAD = {"Exception", "BaseException"}


def silent_broad_handlers(source: str) -> list[int]:
    """Line numbers of ``except:`` / ``except Exception:`` / ``except BaseException:`` whose whole body is ``pass``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if len(node.body) != 1 or not isinstance(node.body[0], ast.Pass):
            continue
        kinds = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
        names = {None if k is None else getattr(k, "id", getattr(k, "attr", "?")) for k in kinds}
        if None in names or names & BROAD:
            found.append(node.lineno)
    return found


class DetectorTests(unittest.TestCase):
    """The detector itself must be able to fail."""

    def test_finds_the_bad_shapes(self):
        for header in ("except Exception:", "except:", "except BaseException:", "except (OSError, Exception):"):
            code = f"try:\n    x()\n{header}  # looks harmless\n    pass\n"
            self.assertEqual(silent_broad_handlers(code), [3], header)

    def test_accepts_the_allowed_shapes(self):
        ok = [
            "try:\n    x()\nexcept OSError:\n    pass\n",
            "try:\n    x()\nexcept (OSError, ValueError):\n    pass\n",
            "try:\n    x()\nexcept Exception:\n    suppressed.note()\n",
            "try:\n    x()\nexcept Exception:\n    log()\n    pass\n",
        ]
        for code in ok:
            self.assertEqual(silent_broad_handlers(code), [], code)


class TreeTests(unittest.TestCase):
    def test_no_silent_broad_handlers_in_src(self):
        bad = []
        for path in sorted(SRC.rglob("*.py")):
            bad += [f"{path.relative_to(SRC)}:{line}" for line in silent_broad_handlers(path.read_text("utf-8"))]
        self.assertEqual(bad, [], "use `suppressed.note()` (core.system.suppressed) or catch a narrower exception")


if __name__ == "__main__":
    unittest.main()
