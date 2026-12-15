"""The ``--doctor`` check: a report that never raises, a failing folder fails it, and the JSON form parses."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core.system import integration


class DoctorTests(unittest.TestCase):
    def test_every_check_has_a_name_and_a_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            checks = integration.doctor_report(tmp)
        self.assertTrue(checks)
        for check in checks:
            self.assertEqual(set(check), {"name", "ok", "detail", "required"})

    def test_a_folder_that_is_a_file_fails_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "file"
            blocker.write_text("x")
            checks = integration.doctor_report(str(blocker / "sub"))
        folder = next(c for c in checks if c["name"] == "Download folder")
        self.assertFalse(folder["ok"])

    def test_json_output_parses_and_the_exit_code_follows_the_required_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "file"
            blocker.write_text("x")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = integration.cli_main(["--doctor", "--json", "--folder", str(blocker / "sub")])
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(out.getvalue())["ok"])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = integration.cli_main(["--doctor", "--json", "--folder", str(Path(tmp) / "ok")])
            data = json.loads(out.getvalue())
        self.assertEqual(code, 0 if data["ok"] else 1)


if __name__ == "__main__":
    unittest.main()
