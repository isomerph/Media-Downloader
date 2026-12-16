"""P3 #51: a burst of tray balloons is capped."""

import unittest

import _testkit  # noqa: F401
from ui.toolkit.notify_throttle import NotifyThrottle


class ThrottleTests(unittest.TestCase):
    def test_caps_a_burst_then_recovers(self):
        now = [0.0]
        t = NotifyThrottle(max_events=3, window_seconds=10, clock=lambda: now[0])
        self.assertEqual([t.allow() for _ in range(5)], [True, True, True, False, False])
        self.assertEqual(t.take_suppressed(), 2)
        now[0] = 10.5
        self.assertTrue(t.allow())


if __name__ == "__main__":
    unittest.main()
