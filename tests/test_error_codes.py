"""The error code table is complete, consistent with the classifier and the retry switches, and documented (C8)."""

import sys
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from core.base import ERROR_CATEGORIES, RETRY_CATEGORY_KEYS
from core.history import error_classify as E

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import make_error_codes  # noqa: E402


class ErrorCodeTests(unittest.TestCase):
    def setUp(self):
        self.rows = {r["code"]: r for r in E.error_code_table()}

    def test_every_code_is_listed_once_and_has_text(self):
        codes = [r["code"] for r in E.error_code_table()]
        self.assertEqual(len(codes), len(set(codes)))
        for row in self.rows.values():
            self.assertTrue(row["title"] and row["icon"], row["code"])

    def test_every_category_the_app_can_produce_is_in_the_table(self):
        produced = {c for c, _r, _p in E._CATEGORY_RULES} | set(ERROR_CATEGORIES) | set(E._EXTRA_CATEGORY_META)
        self.assertEqual(produced - set(self.rows), set())
        self.assertIn("unknown", self.rows)

    def test_a_retryable_category_always_has_a_setting_that_allows_the_retry(self):
        """The bug this table found: DNS failures were retryable but no setting let the queue retry them."""
        for code, row in self.rows.items():
            if row["retry"] != "no":
                self.assertTrue(row["setting"], f"{code} is retryable but has no retry setting")
        self.assertEqual(self.rows["host_not_found"]["setting"], "retry_network")

    def test_every_retry_setting_belongs_to_a_known_category(self):
        for code in RETRY_CATEGORY_KEYS:
            self.assertIn(code, self.rows)
            self.assertNotEqual(self.rows[code]["retry"], "no", f"{code} has a setting but is never retryable")

    def test_the_table_agrees_with_the_classifier(self):
        samples = {
            "network": "Connection reset by peer",
            "host_not_found": "failed to resolve hostname",
            "disk": "No space left on device",
        }
        for code, message in samples.items():
            info = E.categorize_error(message)
            self.assertEqual(info["category"], code)
            self.assertEqual(info["retryable"], self.rows[code]["retry"] != "no", code)

    def test_a_dns_failure_is_retried_when_network_retries_are_on(self):
        for message in ("failed to resolve 'x'", "Temporary failure in name resolution", "getaddrinfo failed"):
            info = E.categorize_error(message)
            self.assertEqual(RETRY_CATEGORY_KEYS.get(info["category"]), "retry_network", message)
            self.assertTrue(info["retryable"], message)

    def test_the_document_is_up_to_date(self):
        self.assertEqual(make_error_codes.OUT.read_text(encoding="utf-8"), make_error_codes.render())


if __name__ == "__main__":
    unittest.main()
