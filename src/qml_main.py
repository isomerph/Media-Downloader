"""Launch the new Qt Quick interface (preview, runs beside the existing app).

    python src/qml_main.py

Set QT_QUICK_BACKEND=software if your graphics driver misbehaves.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
for _path in (os.path.join(_HERE, "ui"), _HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from bridge.qml_app import run  # noqa: E402
from core.pyenv import repair_lazy_imports  # noqa: E402

repair_lazy_imports()

if __name__ == "__main__":
    sys.exit(run())
