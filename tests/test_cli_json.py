"""P3 #32: --json prints one JSON document for downloads and dry runs."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import _testkit  # noqa: F401
from core.system import integration


class JsonReportTests(unittest.TestCase):
    def test_a_result_keeps_only_what_a_script_needs(self):
        entry = {
            "status": "Done",
            "title": "T",
            "url": "https://x.test/a",
            "file_path": "/d/a.mp4",
            "cookies": "SECRET",
            "options": {},
        }
        self.assertEqual(
            integration._json_result(entry),
            {"status": "Done", "title": "T", "url": "https://x.test/a", "file_path": "/d/a.mp4"},
        )

    def test_report_shape(self):
        report = integration._json_report([{"status": "Failed"}], ["x"], False, 1)
        self.assertEqual(report["exit_code"], 1)
        self.assertFalse(report["ok"])
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["results"], [{"status": "Failed"}])

    def test_dry_run_prints_json_only_on_stdout(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("core.base.configure_logging"),
            patch("core.base.load_settings", return_value={}),
            patch("core.base.validate_settings", side_effect=lambda s: s),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = integration.cli_main(["--url", "https://example.com/v", "--dry-run", "--json"])
        self.assertEqual(code, 0)
        document = json.loads(out.getvalue())
        self.assertTrue(document["dry_run"])
        self.assertEqual(document["would_queue"], ["https://example.com/v"])
        self.assertEqual([entry["host"] for entry in document["logins"]], ["example.com"])


if __name__ == "__main__":
    unittest.main()
