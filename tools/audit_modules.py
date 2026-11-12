"""Generate the QML-migration audit documents from the real source tree.

Usage:  python tools/audit_modules.py            (writes docs/QML_MIGRATION/*.md)

Classifies every module under src/core and src/ui by what it imports and
defines, builds the import graph, and reports cycles. Static analysis only
(ast), so it never imports the app.
"""
import ast
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
OUT = ROOT / "docs" / "QML_MIGRATION"

QT_PREFIXES = ("PySide6", "PyQt")
WIDGET_NAMES = {"QWidget", "QDialog", "QMainWindow", "QPushButton", "QLabel", "QTreeWidget", "QListWidget",
                "QTableWidget", "QMessageBox", "QFileDialog", "QComboBox", "QLineEdit", "QToolButton", "QMenu"}


def module_name(path: Path) -> str:
    return ".".join(path.relative_to(SRC).with_suffix("").parts)


def analyse(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(text)
    imports, qt_widgets, qt_core, signals, threads, classes = set(), set(), set(), 0, 0, []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
            if node.module.startswith(QT_PREFIXES):
                for alias in node.names:
                    (qt_widgets if alias.name in WIDGET_NAMES or node.module.endswith("QtWidgets") else qt_core).add(alias.name)
        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "id", getattr(func, "attr", ""))
            if name == "Signal":
                signals += 1
            if name in ("Thread", "run_in_background", "ThreadPoolExecutor", "QThreadPool", "QThread"):
                threads += 1
    uses_qt = any(i.startswith(QT_PREFIXES) for i in imports)
    uses_widgets = any(i.endswith("QtWidgets") for i in imports)
    return {
        "name": module_name(path), "path": str(path.relative_to(ROOT)), "lines": len(text.splitlines()),
        "imports": imports, "uses_qt": uses_qt, "uses_widgets": uses_widgets, "signals": signals,
        "threads": threads, "classes": classes,
        "persist": any(w in text for w in ("save_settings", "save_history", "save_queue", "_atomic_write_json", "save_subscriptions")),
    }


def classify(info: dict) -> str:
    area = info["name"].split(".")[0]
    persist = info["persist"]
    if area == "core":
        if info["uses_qt"]:
            return "Shared infrastructure (Qt-aware core)"
        return "Pure backend"
    if info["uses_widgets"]:
        heavy_logic = info["threads"] or persist or info["lines"] > 1500
        return "Mixed UI/backend" if heavy_logic else "UI presentation"
    if info["uses_qt"]:
        return "Shared infrastructure (Qt, no widgets)" if info["threads"] or info["signals"] else "UI presentation"
    return "Pure backend"


def local_deps(info: dict, known: dict) -> set:
    out = set()
    for imp in info["imports"]:
        for candidate in (imp, imp.replace("ui.", "", 1) if imp.startswith("ui.") else None):
            if not candidate:
                continue
            for name in (candidate, f"core.{candidate}", f"ui.{candidate}"):
                if name in known and name != info["name"]:
                    out.add(name)
    return out


def find_cycles(graph: dict) -> list:
    cycles, state, stack = [], {}, []

    def visit(node):
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            if state.get(nxt) == 1:
                cycles.append(stack[stack.index(nxt):] + [nxt])
            elif nxt not in state:
                visit(nxt)
        stack.pop()
        state[node] = 2

    sys.setrecursionlimit(10000)
    for n in sorted(graph):
        if n not in state:
            visit(n)
    unique, seen = [], set()
    for c in cycles:
        key = frozenset(c)
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def main() -> None:
    files = sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts and p.name != "__init__.py")
    infos = {module_name(p): analyse(p) for p in files}
    for info in infos.values():
        info["class"] = classify(info)
    graph = {n: local_deps(i, infos) for n, i in infos.items()}
    reverse = defaultdict(set)
    for n, deps in graph.items():
        for d in deps:
            reverse[d].add(n)
    cycles = find_cycles(graph)
    OUT.mkdir(parents=True, exist_ok=True)

    by_class = defaultdict(list)
    for info in infos.values():
        by_class[info["class"]].append(info)
    total_lines = sum(i["lines"] for i in infos.values())

    (OUT / "01_ARCHITECTURE_AUDIT.md").write_text("\n".join([
        "# 01 — Architecture audit", "",
        "_Generated by `tools/audit_modules.py` (static analysis). Re-run after refactors._", "",
        f"- Modules analysed: **{len(infos)}** ({sum(1 for n in infos if n.startswith('core.'))} core, "
        f"{sum(1 for n in infos if n.startswith('ui.'))} ui), **{total_lines:,}** lines.",
        f"- Import cycles between local modules: **{len(cycles)}**.", "",
        "## Modules by classification", "",
        "| Classification | Modules | Lines |", "|---|---|---|",
        *[f"| {k} | {len(v)} | {sum(i['lines'] for i in v):,} |" for k, v in sorted(by_class.items())], "",
        "## Largest modules (where mixed responsibilities hide)", "",
        "| Module | Lines | Classification | Signals | Background-work calls |", "|---|---|---|---|---|",
        *[f"| `{i['name']}` | {i['lines']:,} | {i['class']} | {i['signals']} | {i['threads']} |"
          for i in sorted(infos.values(), key=lambda x: -x["lines"])[:15]], "",
        "## Reading this",
        "- **Pure backend** modules can be exposed to QML unchanged through bridges.",
        "- **Mixed UI/backend** modules contain widget code *and* workflow logic; extract the workflow first "
        "(see `04_MIGRATION_DECISIONS.md`).",
        "- The classification is heuristic (imports, size, threading, persistence calls). Treat it as a map to "
        "inspect, not a verdict.", ""]), encoding="utf-8")

    rows = []
    for info in sorted(infos.values(), key=lambda x: (x["class"], x["name"])):
        rows.append(f"| `{info['name']}` | {info['class']} | {info['lines']:,} | "
                    f"{'yes' if info['uses_widgets'] else 'no'} | {info['signals']} | {info['threads']} | "
                    f"{'yes' if info['persist'] else ''} |")
    (OUT / "02_MODULE_CLASSIFICATION.md").write_text("\n".join([
        "# 02 — Module classification", "",
        "| Module | Classification | Lines | QtWidgets | Signals | Bg work | Persists |", "|---|---|---|---|---|---|---|",
        *rows, ""]), encoding="utf-8")

    hubs = sorted(infos, key=lambda n: -len(reverse[n]))[:15]
    dep_lines = []
    for n in sorted(infos):
        deps = sorted(graph[n])
        if deps:
            dep_lines.append(f"- `{n}` → " + ", ".join(f"`{d}`" for d in deps))
    (OUT / "03_DEPENDENCY_MAP.md").write_text("\n".join([
        "# 03 — Dependency map", "",
        "## Most depended-on modules", "", "| Module | Imported by |", "|---|---|",
        *[f"| `{n}` | {len(reverse[n])} |" for n in hubs], "",
        "## Import cycles", "",
        *( [f"- " + " → ".join(f"`{x}`" for x in c) for c in cycles] or ["None found among local modules."]), "",
        "## Does core depend on the UI?", "",
        *( [f"- `{n}` imports " + ", ".join(f"`{d}`" for d in sorted(graph[n]) if d.startswith('ui.'))
            for n in sorted(infos) if n.startswith('core.') and any(d.startswith('ui.') for d in graph[n])]
           or ["No: nothing under `src/core` imports `src/ui`."]), "",
        "## Full local import list", "", *dep_lines, ""]), encoding="utf-8")
    print(f"audited {len(infos)} modules, {len(cycles)} cycle(s)")


if __name__ == "__main__":
    main()
