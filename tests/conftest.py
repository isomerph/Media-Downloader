"""pytest conftest: install _qt_test_setup BEFORE any test module is
imported. Without this, pytest imports test files (which may contain
`from core.X import ...` or `import theme`) before running anything;
if the finders aren't installed first, collection fails.
"""

import sys
from pathlib import Path

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

# The import itself has the side effects (sys.path + finders + Qt
# message handler); we don't need to call anything.
import _qt_test_setup  # noqa: F401,E402