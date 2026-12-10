"""``--self-test`` (ui/selftest.py) is what CI runs against a built package; here it runs against the source."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


class SelfTestTests(unittest.TestCase):
    def run_self_test(self, **env):
        return subprocess.run(
            [sys.executable, str(SRC / "ui" / "main.py"), "--self-test"],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", **env},
        )

    def test_passes_and_reports_each_check(self):
        result = self.run_self_test()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for expected in (
            "[ok] required packages",
            "[ok] bundled resources",
            "[ok] settings defaults",
            "[ok] main window",
            "self test passed",
        ):
            self.assertIn(expected, result.stdout)

    def test_a_broken_check_fails_the_run(self):
        code = (
            f"import sys; sys.path.insert(0, {str(SRC)!r}); import core.constants as c; "
            "c.APP_ICON_PATH = c.APP_ICON_PATH.with_name('nope.ico'); "
            "from ui.selftest import run; sys.exit(run())"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("[FAIL] bundled resources", result.stdout)


if __name__ == "__main__":
    unittest.main()
