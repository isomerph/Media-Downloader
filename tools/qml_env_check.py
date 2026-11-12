"""Check that this machine can run the new Qt Quick interface.

Usage:  python tools/qml_env_check.py

Prints a PASS/FAIL line for every requirement and exits non-zero on any failure.
It loads a tiny QML file (Controls, MultiEffect, animation, SVG) with the real
engine, so a missing plugin or DLL shows up here instead of inside the app.
"""
import os
import sys
import tempfile
from pathlib import Path

results = []


def check(name, fn):
    try:
        detail = fn()
        results.append((True, name, detail or ""))
    except Exception as exc:  # noqa: BLE001
        results.append((False, name, f"{type(exc).__name__}: {exc}"))


def versions():
    import PySide6
    from PySide6.QtCore import qVersion
    return f"Python {sys.version.split()[0]}, PySide6 {PySide6.__version__}, Qt {qVersion()}"


def quick_import():
    from PySide6.QtQml import QQmlApplicationEngine  # noqa: F401
    from PySide6.QtQuick import QQuickView  # noqa: F401
    from PySide6.QtQuickControls2 import QQuickStyle  # noqa: F401


def qml_loads():
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    QQuickStyle.setStyle("Basic")
    app = QGuiApplication.instance() or QGuiApplication([])
    qml = """
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Effects
ApplicationWindow {
    id: win; visible: false; width: 320; height: 200
    property bool ok: false
    Rectangle { id: card; width: 80; height: 80; radius: 20; color: "#A78BFA"
        layer.enabled: true
        layer.effect: MultiEffect { shadowEnabled: true; blurMax: 16 } }
    Button { id: b; text: "Hi" }
    NumberAnimation { id: anim; target: card; property: "x"; to: 40; duration: 20; running: true }
    Component.onCompleted: ok = true
}
"""
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.qml"
        path.write_text(qml, encoding="utf-8")
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
        engine.load(QUrl.fromLocalFile(str(path)))
        app.processEvents()
        roots = engine.rootObjects()
        if not roots:
            raise RuntimeError("; ".join(warnings) or "QML did not load")
        if warnings:
            raise RuntimeError("; ".join(warnings))
        return "Controls, Layouts, MultiEffect and animations loaded"


def svg_support():
    from PySide6.QtSvg import QSvgRenderer  # noqa: F401
    from PySide6.QtCore import QByteArray
    r = QSvgRenderer(QByteArray(b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'))
    if not r.isValid():
        raise RuntimeError("SVG renderer rejected a valid file")


def fonts():
    here = Path(__file__).resolve().parent.parent
    folder = here / "assets" / "fonts"
    if not folder.is_dir():
        return "assets/fonts not found (the app falls back to system fonts)"
    n = len(list(folder.glob("*.ttf")) + list(folder.glob("*.otf")))
    return f"{n} bundled font file(s)"


def graphics():
    from PySide6.QtGui import QGuiApplication, QOpenGLContext
    app = QGuiApplication.instance() or QGuiApplication([])
    backend = os.environ.get("QSG_RHI_BACKEND") or os.environ.get("QT_QUICK_BACKEND") or "default"
    return f"scene graph backend: {backend}"


check("Versions", versions)
check("QtQuick / QtQml / QuickControls2 import", quick_import)
check("QML loads with Controls + MultiEffect + animation", qml_loads)
check("SVG icons", svg_support)
check("Bundled fonts", fonts)
check("Graphics backend", graphics)

failed = 0
for ok, name, detail in results:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    failed += 0 if ok else 1
if failed:
    print("\nIf Qt Quick Controls fails with 'module could not be found': reinstall the full wheel\n"
          "  python -m pip install --force-reinstall PySide6\n"
          "and make sure the Microsoft Visual C++ Redistributable (x64) is installed.\n"
          "Try the software renderer with:  set QT_QUICK_BACKEND=software")
sys.exit(1 if failed else 0)
