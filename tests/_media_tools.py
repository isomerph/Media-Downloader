"""FFmpeg/FFprobe for tests, found exactly the way the application finds them.

The app searches its bundled ``bin/`` folder, the project root, ``~/Downloads``, ``~/bin``, the standard
POSIX bin dirs, ``PATH`` and an ``MD_BIN_DIR`` override (``core.utils.find_ffmpeg`` /
``core.media.find_ffprobe``). Tests reuse those functions, so an ffmpeg that works for the app also works
for the tests, with no machine-specific paths.
"""
import sys
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from core.media import find_ffprobe  # noqa: E402
from core.utils import find_ffmpeg  # noqa: E402

FFMPEG = find_ffmpeg()
FFPROBE = find_ffprobe()

_WHERE = ("not found. The app looks in its bin/ folder, the project root, ~/Downloads, ~/bin, PATH and $MD_BIN_DIR; "
          "put ffmpeg and ffprobe in any of those to run this test")

requires_ffmpeg = unittest.skipUnless(FFMPEG, "ffmpeg " + _WHERE)
requires_ffmpeg_and_ffprobe = unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg and ffprobe " + _WHERE)


def need_ffmpeg(case: unittest.TestCase) -> str:
    """For use inside a test: skip with the diagnostic when ffmpeg is missing, otherwise return its path."""
    if not FFMPEG:
        case.skipTest("ffmpeg " + _WHERE)
    return FFMPEG
