"""The start-up warm-up runs once, in the background, and a failing step never stops the others."""

import unittest
from unittest.mock import patch

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core.net import warmup


class WarmupTests(unittest.TestCase):
    def test_every_step_runs_and_a_failure_does_not_stop_the_rest(self):
        warmup.last_seconds.clear()
        with patch.object(warmup, "_step", wraps=warmup._step) as step:
            warmup.run()
        self.assertEqual([c.args[0] for c in step.call_args_list], ["yt-dlp", "routing", "torrents"])
        self.assertEqual(set(warmup.last_seconds), {"yt-dlp", "routing", "torrents"})

    def test_step_swallows_errors(self):
        def boom():
            raise RuntimeError("no")

        warmup._step("x", boom)
        self.assertIn("x", warmup.last_seconds)

    def test_start_only_begins_once(self):
        warmup._started.clear()
        with patch.object(warmup.threading, "Thread") as thread:
            self.assertTrue(warmup.start())
            self.assertFalse(warmup.start())
        thread.assert_called_once()
        warmup._started.set()


if __name__ == "__main__":
    unittest.main()
