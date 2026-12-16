"""P3 #42: a batch preflight lists which hosts have a saved login, without exposing passwords."""

import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from core.net import logins
from core.net.login_preflight import check_batch, hosts_without_login


class PreflightTests(unittest.TestCase):
    def test_reports_saved_in_url_and_missing_logins(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "logins.json"
            logins.set_login("a.test", "bob", "pw-secret", path=path)
            urls = [
                "https://a.test/one",
                "https://a.test/two",
                "https://user:pw@b.test/x",
                "https://c.test/y",
            ]
            report = check_batch(urls, path)
            self.assertEqual(
                report,
                [
                    {"host": "a.test", "count": 2, "login": "saved"},
                    {"host": "b.test", "count": 1, "login": "in-url"},
                    {"host": "c.test", "count": 1, "login": "none"},
                ],
            )
            self.assertNotIn("pw-secret", str(report))
            self.assertEqual(hosts_without_login(urls, path), ["c.test"])


if __name__ == "__main__":
    unittest.main()
