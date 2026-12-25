"""The quarantine list for flaky tests is valid and has no expired entry; the runner honours it (E13)."""

import datetime as dt
import unittest

import _testkit  # noqa: F401
import quarantine as Q

TODAY = dt.date(2026, 12, 25)
GOOD = {"file": "test_a.py", "owner": "me", "reason": "times out on the Windows runner", "expires": "2027-01-15"}


class PolicyTests(unittest.TestCase):
    def test_the_real_list_is_valid_and_not_expired(self):
        existing = {p.name for p in Q.PATH.parent.glob("test_*.py")}
        self.assertEqual(Q.problems(Q.load(), dt.date.today(), existing), [])

    def test_a_good_entry_has_no_problems(self):
        self.assertEqual(Q.problems([GOOD], TODAY, {"test_a.py"}), [])

    def test_each_kind_of_problem_is_named(self):
        cases = {
            "missing owner": ({**GOOD, "owner": " "}, "missing owner"),
            "no such file": ({**GOOD, "file": "test_gone.py"}, "no such test file"),
            "bad date": ({**GOOD, "expires": "soon"}, "not a date"),
            "expired": ({**GOOD, "expires": "2026-12-01"}, "expired on"),
            "too long": ({**GOOD, "expires": "2027-06-01"}, "more than 60 days"),
        }
        for label, (entry, text) in cases.items():
            found = Q.problems([entry], TODAY, {"test_a.py"})
            self.assertTrue(any(text in f for f in found), f"{label}: {found}")
        self.assertTrue(any("twice" in f for f in Q.problems([GOOD, GOOD], TODAY, {"test_a.py"})))

    def test_only_an_unexpired_entry_excuses_a_failure(self):
        self.assertEqual(Q.active([GOOD], "test_a.py", TODAY), GOOD)
        self.assertIsNone(Q.active([GOOD], "test_b.py", TODAY))
        self.assertIsNone(Q.active([{**GOOD, "expires": "2026-12-24"}], "test_a.py", TODAY))
        self.assertIsNone(Q.active([{**GOOD, "expires": "nonsense"}], "test_a.py", TODAY))

    def test_the_report_is_visible_even_when_empty(self):
        self.assertEqual(Q.report([], TODAY), "Quarantine: none.")
        text = Q.report([GOOD, {**GOOD, "file": "test_b.py", "expires": "2026-12-01"}], TODAY)
        self.assertIn("test_a.py [active]", text)
        self.assertIn("test_b.py [EXPIRED]", text)

    def test_a_broken_list_file_reads_as_empty(self):
        from pathlib import Path

        self.assertEqual(Q.load(Path("/no/such/quarantine.json")), [])


if __name__ == "__main__":
    unittest.main()
