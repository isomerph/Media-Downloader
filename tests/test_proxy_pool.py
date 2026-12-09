"""Proxy lists: parsing, rotation, failover and the queue manager's use of the pool."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.base import SynchronousScheduler  # noqa: E402
from core.downloads.queue_manager import QueueManager  # noqa: E402
from core.net.proxy_pool import MAX_PROXIES, ProxyPool, mask_proxy, parse_proxy_list  # noqa: E402
from core.utils import categorize_error  # noqa: E402


class FakeClock:
    now = 1000.0

    def __call__(self):
        return self.now


class ParseTests(unittest.TestCase):
    def test_separators_and_duplicates(self):
        good, bad = parse_proxy_list("http://a:1, socks5://b:2;http://a:1\nhttps://c:3  ")
        self.assertEqual(good, ["http://a:1", "socks5://b:2", "https://c:3"])
        self.assertEqual(bad, [])

    def test_unusable_entries_are_reported_not_used(self):
        good, bad = parse_proxy_list(
            "file:///etc/passwd javascript:alert(1) justahost:80 http://nohostport http://h:99999 http://h:80/path "
            "ftp://h:21 http://h:\u0668\u0660 http://ok:8080"
        )
        self.assertEqual(good, ["http://ok:8080"])
        self.assertEqual(len(bad), 8)

    def test_credentials_are_allowed_and_masked(self):
        good, _ = parse_proxy_list("http://user:p%40ss@host:8080")
        self.assertEqual(good, ["http://user:p%40ss@host:8080"])
        self.assertEqual(mask_proxy(good[0]), "http://***@host:8080")
        self.assertEqual(mask_proxy("http://host:8080"), "http://host:8080")
        self.assertNotIn("p%40ss", mask_proxy(good[0]))

    def test_junk_input_never_raises(self):
        for junk in (None, 5, b"x", "", "   ", "\x00", "http://[::1", "http://:80", "://", "," * 50):
            parse_proxy_list(junk)
        self.assertEqual(parse_proxy_list(None), ([], []))

    def test_list_is_capped(self):
        text = " ".join(f"http://h{i}:80" for i in range(MAX_PROXIES + 20))
        self.assertEqual(len(parse_proxy_list(text)[0]), MAX_PROXIES)


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.pool = ProxyPool(["http://a:1", "http://b:2", "http://c:3"], clock=self.clock)

    def test_round_robin(self):
        self.assertEqual([self.pool.pick() for _ in range(4)], ["http://a:1", "http://b:2", "http://c:3", "http://a:1"])

    def test_failed_proxy_is_skipped_until_the_cooldown_ends(self):
        self.pool.report_failure("http://b:2")
        picks = [self.pool.pick() for _ in range(4)]
        self.assertNotIn("http://b:2", picks)
        self.clock.now += self.pool.cooldown + 1
        self.assertIn("http://b:2", [self.pool.pick() for _ in range(3)])

    def test_success_clears_a_failure(self):
        self.pool.report_failure("http://a:1")
        self.pool.report_success("http://a:1")
        self.assertIn("http://a:1", self.pool.healthy())

    def test_when_all_have_failed_the_oldest_failure_is_used_never_none(self):
        for proxy in ("http://a:1", "http://b:2", "http://c:3"):
            self.clock.now += 1
            self.pool.report_failure(proxy)
        self.assertEqual(self.pool.healthy(), [])
        self.assertEqual(self.pool.pick(), "http://a:1")  # a download must not silently go out unproxied

    def test_unknown_proxy_reports_are_ignored(self):
        self.pool.report_failure("http://zzz:9")
        self.pool.report_failure(None)
        self.pool.report_success(None)
        self.assertEqual(len(self.pool.healthy()), 3)

    def test_empty_pool(self):
        self.assertFalse(ProxyPool([]))
        self.assertIsNone(ProxyPool([]).pick())


class ErrorCategoryTests(unittest.TestCase):
    def test_proxy_failures_are_their_own_retryable_category(self):
        for message in (
            "ERROR: Unable to connect to proxy",
            "ProxyError('Cannot connect to proxy.')",
            "Tunnel connection failed: 403 Forbidden",
            "SOCKS5 proxy server sent invalid data",
            "407 Proxy Authentication Required",
        ):
            info = categorize_error(message)
            self.assertEqual(info["category"], "proxy", message)
            self.assertTrue(info["retryable"], message)

    def test_site_errors_are_not_blamed_on_the_proxy(self):
        self.assertNotEqual(categorize_error("HTTP Error 404: Not Found")["category"], "proxy")
        self.assertEqual(categorize_error("Connection refused")["category"], "network")


class ManagerTests(unittest.TestCase):
    def manager(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        manager.proxy_pool = ProxyPool(["http://a:1", "http://b:2"])
        return manager

    def test_each_download_takes_the_next_proxy(self):
        manager = self.manager()
        first, second = {"options": {"proxy": "http://a:1"}}, {"options": {"proxy": "http://a:1"}}
        manager._pick_pool_proxy(first)
        manager._pick_pool_proxy(second)
        self.assertEqual([first["options"]["proxy"], second["options"]["proxy"]], ["http://a:1", "http://b:2"])
        self.assertEqual(second["_pool_proxy"], "http://b:2")

    def test_a_retry_after_a_proxy_failure_uses_another_proxy(self):
        manager = self.manager()
        item = {"options": {"proxy": "http://a:1"}}
        manager._pick_pool_proxy(item)
        manager.proxy_pool.report_failure(item["_pool_proxy"])
        manager._pick_pool_proxy(item)
        self.assertEqual(item["options"]["proxy"], "http://b:2")

    def test_items_without_a_pool_proxy_are_left_alone(self):
        manager = self.manager()
        for options in ({}, {"proxy": ""}, {"proxy": "http://other:9"}):
            item = {"options": dict(options)}
            manager._pick_pool_proxy(item)
            self.assertEqual(item["options"], options)
            self.assertNotIn("_pool_proxy", item)
        manager.proxy_pool = None
        item = {"options": {"proxy": "http://a:1"}}
        manager._pick_pool_proxy(item)
        self.assertNotIn("_pool_proxy", item)


if __name__ == "__main__":
    unittest.main()
