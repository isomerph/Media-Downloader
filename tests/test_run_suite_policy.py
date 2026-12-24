"""The suite runner must not turn a first failure into a pass (CQ-002)."""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _testkit  # noqa: F401
import run_suite


class RunnerPolicyTests(unittest.TestCase):
    def run_main(self, results):
        """``results``: the (ok, output) answers for successive run_file calls."""
        answers = iter((ok, out, 0.1) for ok, out in results)
        out = io.StringIO()
        with (
            mock.patch.object(run_suite, "test_files", return_value=[Path("test_x.py")]),
            mock.patch.object(run_suite, "run_file", side_effect=lambda *_a: next(answers)),
            redirect_stdout(out),
        ):
            code = run_suite.main(["run_suite.py"])
        return code, out.getvalue()

    def test_a_pass_is_a_pass(self):
        code, text = self.run_main([(True, "Ran 2 tests in 0.1s\nOK")])
        self.assertEqual(code, 0)
        self.assertNotIn("FLAKY", text)

    def test_a_failure_that_passes_on_retry_still_fails_the_run(self):
        code, text = self.run_main([(False, "Ran 2 tests in 0.1s\nFAILED"), (True, "Ran 2 tests in 0.1s\nOK")])
        self.assertEqual(code, 1)
        self.assertIn("FLAKY", text)
        self.assertIn("FAILED FILES: test_x.py", text)

    def test_two_failures_fail_the_run(self):
        code, text = self.run_main([(False, "Ran 1 test in 0.1s\nFAILED"), (False, "Ran 1 test in 0.1s\nFAILED")])
        self.assertEqual(code, 1)
        self.assertNotIn("FLAKY", text)


if __name__ == "__main__":
    unittest.main()
