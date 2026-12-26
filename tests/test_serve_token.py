import io
import os
import unittest
from contextlib import redirect_stderr
from unittest import mock

import _testkit  # noqa: F401  (must come first)
from core.system import integration


class TokenStrengthTests(unittest.TestCase):
    def test_empty_is_fine(self):
        self.assertEqual(integration.check_token_strength(""), ("", []))

    def test_short_is_refused(self):
        refusal, _ = integration.check_token_strength("abc123")
        self.assertIn("at least 16", refusal)

    def test_sample_placeholder_is_refused(self):
        sample = "change-me-to-a-long-random-value"  # the value the sample compose file used to ship
        self.assertGreaterEqual(len(sample), 16)
        for value in (sample, "ChangeMe1234567890XYZ", "please-REPLACE-ME-0123456789"):
            refusal, _ = integration.check_token_strength(value)
            self.assertIn("placeholder", refusal, value)

    def test_weak_values_warn_but_start(self):
        refusal, warnings = integration.check_token_strength("aaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        self.assertEqual(refusal, "")
        self.assertTrue(any("few different" in w for w in warnings))
        refusal, warnings = integration.check_token_strength("my-password-9f3k2j5h8d1s7a4q")
        self.assertEqual(refusal, "")
        self.assertTrue(any("common word" in w for w in warnings))
        refusal, warnings = integration.check_token_strength("k3j9x0v7q2m8z5w1p4")
        self.assertEqual(refusal, "")
        self.assertTrue(any("short" in w for w in warnings))

    def test_a_long_random_token_is_clean(self):
        self.assertEqual(integration.check_token_strength("8f3a9c1d7b2e4f60a5c8d3e1b9f27a64c0d5e8f1"), ("", []))


class ServeRefusesPlaceholderTests(unittest.TestCase):
    def test_serve_main_exits_before_doing_anything(self):
        err = io.StringIO()
        env = {"MDU_API_TOKEN": "change-me-to-a-long-random-value"}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(integration, "acquire_process_lock", side_effect=AssertionError("must not start")),
            redirect_stderr(err),
        ):
            code = integration.serve_main([])
        self.assertEqual(code, 2)
        self.assertIn("placeholder", err.getvalue())


if __name__ == "__main__":
    unittest.main()
