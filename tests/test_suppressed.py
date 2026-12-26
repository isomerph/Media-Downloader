"""Swallowed failures are counted, redacted and bounded (R07)."""

import threading
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import _testkit  # noqa: F401
from core.system import diagnostics_bundle, suppressed


class SuppressedTests(unittest.TestCase):
    def setUp(self):
        suppressed.reset()
        self.addCleanup(suppressed.reset)

    def test_counts_per_place_and_keeps_the_last_message(self):
        suppressed.record("a", ValueError("one"))
        suppressed.record("a", ValueError("two"))
        suppressed.record("b", KeyError("k"))
        rows = {where: (count, message) for where, count, message in suppressed.summary()}
        self.assertEqual(rows["a"][0], 2)
        self.assertIn("two", rows["a"][1])
        self.assertTrue(rows["a"][1].startswith("ValueError"))
        self.assertEqual(rows["b"][0], 1)
        self.assertEqual(suppressed.summary()[0][0], "a")  # most frequent first

    def test_the_stored_message_is_already_redacted(self):
        suppressed.record("x", ValueError("failed for https://user:pw@example.com/v?token=abc123 now"))
        suppressed.record("y", OSError(r"cannot write C:\Users\john\Videos\f.mp4"))
        suppressed.record("z", RuntimeError("Authorization: Bearer abcdefghijklmnop"))
        text = suppressed.summary_text()
        for secret in ("example.com", "pw@", "abc123", "john", "abcdefghijklmnop"):
            self.assertNotIn(secret, text)

    def test_long_messages_are_cut(self):
        suppressed.record("long", ValueError("x" * 5000))
        self.assertLessEqual(len(suppressed.summary()[0][2]), suppressed.MAX_MESSAGE)

    def test_cap_on_distinct_places_but_known_places_keep_counting(self):
        for i in range(suppressed.MAX_PLACES + 10):
            suppressed.record(f"p{i}", ValueError("e"))
        self.assertEqual(len(suppressed.summary()), suppressed.MAX_PLACES)
        suppressed.record("p0", ValueError("again"))
        self.assertEqual(dict((w, c) for w, c, _ in suppressed.summary())["p0"], 2)

    def test_threads_do_not_lose_counts(self):
        def work():
            for _ in range(500):
                suppressed.record("shared", ValueError("e"))

        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(suppressed.summary()[0][1], 4000)

    def test_note_uses_the_exception_being_handled_and_names_the_caller(self):
        def swallow():
            try:
                raise OSError("disk gone")
            except Exception:  # noqa: BLE001 - this is the thing under test
                suppressed.note()

        swallow()
        where, count, message = suppressed.summary()[0]
        self.assertTrue(where.endswith(":swallow"), where)
        self.assertEqual(count, 1)
        self.assertIn("disk gone", message)

    def test_note_outside_a_handler_records_nothing(self):
        suppressed.note()
        self.assertEqual(suppressed.summary(), [])

    def test_empty_summary_text_says_so(self):
        self.assertIn("No suppressed errors", suppressed.summary_text())

    def test_support_bundle_contains_the_summary(self):
        suppressed.record("bundle.test", ValueError("see https://example.com/x"))
        with TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "b.zip")
            result = diagnostics_bundle.create_bundle(out, {}, {})
            self.assertTrue(result[0], result)
            with zipfile.ZipFile(out) as zf:
                text = zf.read("suppressed_errors.txt").decode()
        self.assertIn("bundle.test", text)
        self.assertNotIn("example.com", text)
        self.assertIn("suppressed_errors.txt", diagnostics_bundle.describe_bundle_contents({}, {}))


if __name__ == "__main__":
    unittest.main()
