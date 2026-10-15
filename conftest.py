# conftest.py  — project root
"""
Makes the src/ layout importable for the test suite.

The application's modules use flat imports (`from utils import ...`,
`from queue_manager import ...`), so `src/` itself must be on
sys.path. With the modules now in src/, the tests' old
`sys.path.insert(0, <project root>)` bootstrap put the wrong
directory on the path and every top-level import failed.

Doing it here means no test file needs its own bootstrap - and if
the layout changes again, there's one place to update.
"""

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))