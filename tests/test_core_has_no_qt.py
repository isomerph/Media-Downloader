import ast
from pathlib import Path


def _core_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "core"


def _qt_imports(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "PySide6":
                    yield node.lineno, f"import {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split(".")[0] == "PySide6":
                yield node.lineno, f"from {node.module}"


def test_core_does_not_import_qt():
    offenders = []
    for path in _core_dir().rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for lineno, imp in _qt_imports(tree):
            offenders.append(f"{path}:{lineno}: {imp}")
    assert not offenders, "core/ must not import Qt:\n" + "\n".join(offenders)