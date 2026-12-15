import sys
import time
import unittest

import _testkit  # noqa: F401
from core.downloads import workers


@unittest.skipIf(workers.Aria2cProgressFD is None, "aria2c adapter unavailable")
class QuietAria2Tests(unittest.TestCase):
    def test_cancel_is_noticed_while_aria2c_prints_nothing(self):
        calls = []

        class Cancelled(Exception):
            pass

        fd = workers.Aria2cProgressFD.__new__(workers.Aria2cProgressFD)

        def hook(status, info):
            calls.append(time.monotonic())
            if len(calls) >= 3:  # first call is the real line, later ones are the quiet-period checks
                raise Cancelled

        fd._hook_progress = hook
        script = "import time;print('[#a 1.0MiB/2.0MiB(50%) CN:1 DL:1.0MiB]', flush=True);time.sleep(60)"
        started = time.monotonic()
        with self.assertRaises(Cancelled):
            fd._call_process([sys.executable, "-c", script], {})
        self.assertLess(time.monotonic() - started, 15)


if __name__ == "__main__":
    unittest.main()
