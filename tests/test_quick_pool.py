import threading
import unittest

import _testkit  # noqa: F401
from core.downloads import workers


class QuickPoolTests(unittest.TestCase):
    def test_a_check_is_not_stuck_behind_busy_helper_jobs(self):
        gate = threading.Event()
        started = threading.Barrier(workers.helper_pool._max_workers + 1, timeout=5)

        def block():
            started.wait()
            gate.wait(10)

        futures = [workers.helper_pool.submit(block) for _ in range(workers.helper_pool._max_workers)]
        try:
            started.wait()  # every helper thread is now busy
            done = threading.Event()
            workers.run_in_background(lambda: 1, on_done=lambda _r: done.set(), pool=workers.quick_pool)
            self.assertTrue(done.wait(3), "a quick check waited behind the helper pool")
        finally:
            gate.set()
            for f in futures:
                f.result(5)

    def test_pools_are_separate(self):
        self.assertIsNot(workers.quick_pool, workers.helper_pool)
        self.assertIsNot(workers.quick_pool, workers.heavy_pool)


if __name__ == "__main__":
    unittest.main()
