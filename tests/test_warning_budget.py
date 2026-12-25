"""The warning budget (E15): Qt messages and escaped exceptions fail the file that prints them."""

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
import run_suite

TESTS = Path(__file__).resolve().parent


class MarkerTests(unittest.TestCase):
    def test_marker_lines_are_found_and_normal_output_is_not(self):
        out = "ok\nQT-MESSAGE: QWidget::x\nUNHANDLED-EXCEPTION: RuntimeError: gone\nRan 1 test in 0s\n"
        self.assertEqual(len(run_suite.marker_lines(out)), 2)
        self.assertEqual(run_suite.marker_lines("Ran 1 test in 0s\nOK\n"), [])

    def run_snippet(self, body):
        code = f"import sys; sys.path.insert(0, {str(TESTS)!r})\nimport _testkit\n" + textwrap.dedent(body)
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        return done.stdout + done.stderr

    def test_an_unsilenced_qt_message_is_marked(self):
        out = self.run_snippet(
            """
            from PySide6.QtCore import qWarning
            qWarning("QWidget: something odd")
            qWarning("This plugin does not support raise()")
            """
        )
        self.assertEqual(run_suite.marker_lines(out), ["QT-MESSAGE: QWidget: something odd"])

    def test_an_exception_nobody_handled_is_marked_in_main_and_in_threads(self):
        out = self.run_snippet(
            """
            import threading
            t = threading.Thread(target=lambda: 1 / 0, name="worker")
            t.start(); t.join()
            sys.excepthook(RuntimeError, RuntimeError("Internal C++ object already deleted"), None)
            """
        )
        lines = run_suite.marker_lines(out)
        self.assertTrue(any("in thread worker: ZeroDivisionError" in x for x in lines), lines)
        self.assertTrue(any("already deleted" in x for x in lines), lines)

    def test_a_file_that_passes_but_prints_a_marker_fails_the_run(self):
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            probe = Path(d) / "test_probe_noise.py"
            probe.write_text(
                "import sys, unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                "        sys.stderr.write('QT-MESSAGE: noisy\\n')\n"
            )
            with patch.object(run_suite, "TESTS", Path(d)):
                ok, output, _ = run_suite.run_file(probe, [])
        self.assertFalse(ok)
        self.assertIn("WARNING BUDGET EXCEEDED", output)


if __name__ == "__main__":
    unittest.main()
