"""HostLimiter (shared per-server cap with 429 back-off) and NetworkPolicy."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from core.utils import HostLimiter, NetworkPolicy


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class HostLimiterTests(unittest.TestCase):
    def test_cap_is_shared_across_downloads(self):
        lim = HostLimiter(default_cap=3)
        self.assertEqual([lim.try_acquire("h") for _ in range(4)], [True, True, True, False])
        lim.release("h")
        self.assertTrue(lim.try_acquire("h"))
        self.assertTrue(lim.try_acquire("other"))

    def test_force_always_gets_one_connection(self):
        lim = HostLimiter(default_cap=1)
        self.assertTrue(lim.try_acquire("h"))
        self.assertTrue(lim.try_acquire("h", force=True))

    def test_penalty_halves_then_recovers(self):
        clk = Clock()
        lim = HostLimiter(default_cap=8, recovery_seconds=30, clock=clk)
        self.assertEqual(lim.penalize("h"), 4)
        self.assertEqual(lim.penalize("h"), 2)
        self.assertEqual(lim.cap("h"), 2)
        clk.t = 65
        self.assertEqual(lim.cap("h"), 4)
        clk.t = 10_000
        self.assertEqual(lim.cap("h"), 8)

    def test_cap_never_below_one(self):
        lim = HostLimiter(default_cap=2)
        for _ in range(5):
            lim.penalize("h")
        self.assertEqual(lim.cap("h"), 1)


class NetworkPolicyTests(unittest.TestCase):
    def test_from_options(self):
        p = NetworkPolicy.from_options({"proxy": "http://127.0.0.1:8080", "direct_headers": {"X-A": "1"}, "ratelimit": 500})
        self.assertEqual(p.proxy, "http://127.0.0.1:8080")
        self.assertEqual(p.header_dict(), {"X-A": "1"})
        self.assertEqual(p.rate_limit, 500)

    def test_opener_uses_proxy(self):
        import urllib.request
        op = NetworkPolicy(proxy="http://127.0.0.1:8080").opener()
        names = [type(h).__name__ for h in op.handlers]
        self.assertIn("ProxyHandler", names)
        self.assertIsInstance(op, urllib.request.OpenerDirector)


class DirectJobProxyTests(unittest.TestCase):
    def test_proxy_setting_reaches_direct_jobs(self):
        from core.queue_manager import SettingsPanel, build_direct_job
        panel = SettingsPanel({"proxy": "http://127.0.0.1:3128"})
        job = build_direct_job(panel, "/f", {}, "https://x.test/a.zip")
        self.assertEqual(NetworkPolicy.from_options(job.options).proxy, "http://127.0.0.1:3128")
        self.assertNotIn("proxy", build_direct_job(SettingsPanel({}), "/f", {}, "https://x.test/a.zip").options)


if __name__ == "__main__":
    unittest.main()
