"""F33: per-site proxy policy and safe failover. "Proxy required" never goes direct."""

import socket
import unittest
import urllib.error
from unittest import mock

import _testkit  # noqa: F401
from core.base import SynchronousScheduler, validate_settings
from core.downloads.queue_manager import QueueManager
from core.net import proxy_policy as P
from core.net.netpolicy import NetworkPolicy
from core.net.proxy_pool import ProxyPool

A, B = "http://user:s3cret@proxy-a.test:8080", "socks5://proxy-b.test:1080"


def manager(default="auto", rules="", pool=None):
    m = QueueManager(scheduler=SynchronousScheduler())
    m.set_proxy_policy(default, rules)
    m.proxy_pool = pool
    return m


def item(url="http://site.test/a.mp4", proxy=A, **extra):
    return {"url": url, "title": "T", "options": {"proxy": proxy}, **extra}


class RuleTests(unittest.TestCase):
    def test_rules_parse_and_bad_lines_are_reported(self):
        text = (
            "# comment\nExample.com = required\nvideo.example.org = prefer_proxy via http://p1:8080, socks5://p2:1080\n"
            "lan.local = direct\nbogus\nx.com = sometimes\ny.com = direct via http://p:1\nz.com = required via ftp://p:1\n"
        )
        rules, bad = P.parse_rules(text)
        self.assertEqual(
            [(r.site, r.policy) for r in rules],
            [("example.com", "required"), ("video.example.org", "prefer_proxy"), ("lan.local", "direct")],
        )
        self.assertEqual(rules[1].proxies, ("http://p1:8080", "socks5://p2:1080"))
        self.assertEqual(len(bad), 4)

    def test_most_specific_site_wins_and_lookalikes_do_not_match(self):
        rules, _ = P.parse_rules("example.com = required\nmusic.example.com = direct")
        self.assertEqual(P.find_rule(rules, "https://www.example.com/x").policy, "required")
        self.assertEqual(P.find_rule(rules, "https://music.example.com/x").policy, "direct")
        self.assertIsNone(P.find_rule(rules, "https://notexample.com/x"))
        self.assertIsNone(P.find_rule(rules, "https://example.com.evil.org/x"))

    def test_override_beats_rule_beats_default(self):
        rules, _ = P.parse_rules("site.test = direct")
        self.assertEqual(P.resolve("http://site.test/x", rules, "required")[0], "direct")
        self.assertEqual(P.resolve("http://site.test/x", rules, "required", "prefer_proxy")[0], "prefer_proxy")
        self.assertEqual(P.resolve("http://other.test/x", rules, "prefer_direct")[0], "prefer_direct")

    def test_settings_are_checked_and_rules_are_never_exported(self):
        self.assertEqual(validate_settings({})["proxy_policy"], "auto")
        self.assertEqual(validate_settings({"proxy_policy": "nope"})["proxy_policy"], "auto")
        self.assertEqual(len(validate_settings({"proxy_rules": "x" * 9000})["proxy_rules"]), 4000)
        from core.base import _DOWNLOAD_SETTINGS_SECRET_KEYS as secret

        self.assertIn("proxy_rules", secret)


class PolicyTests(unittest.TestCase):
    def route(self, policy, candidates, direct=0, proxy=0):
        return P.choose(policy, candidates, P.RouteState(direct, proxy), lambda: candidates[0], "t")

    def test_direct_only_never_uses_a_proxy(self):
        self.assertIsNone(self.route("direct", [A], proxy=5).proxy)

    def test_required_always_has_a_proxy_and_fails_without_one(self):
        for failures in range(4):
            self.assertEqual(self.route("required", [A], direct=failures, proxy=failures).proxy, A)
        with self.assertRaises(P.ProxyRequiredError):
            self.route("required", [])

    def test_prefer_direct_goes_to_the_proxy_after_a_direct_failure(self):
        self.assertIsNone(self.route("prefer_direct", [A]).proxy)
        self.assertEqual(self.route("prefer_direct", [A], direct=1).proxy, A)
        self.assertIsNone(self.route("prefer_direct", [], direct=3).proxy)  # nothing else exists

    def test_prefer_proxy_tries_each_proxy_once_then_goes_direct(self):
        self.assertEqual(self.route("prefer_proxy", [A, B]).proxy, A)
        self.assertEqual(self.route("prefer_proxy", [A, B], proxy=1).proxy, A)
        self.assertIsNone(self.route("prefer_proxy", [A, B], proxy=2).proxy)
        self.assertIsNone(self.route("prefer_proxy", []).proxy)

    def test_route_allowed(self):
        self.assertFalse(P.route_allowed("required", None))
        self.assertFalse(P.route_allowed("direct", A))
        self.assertTrue(P.route_allowed("prefer_proxy", None))


class ManagerRouteTests(unittest.TestCase):
    def test_default_keeps_the_old_behaviour(self):
        m = manager()
        with_proxy, without = item(), item(proxy="")
        m._apply_route("1", with_proxy)
        m._apply_route("2", without)
        self.assertEqual(with_proxy["options"]["proxy"], A)
        self.assertNotIn("proxy", without["options"])  # the system's own proxy settings stay in charge

    def test_a_rule_sends_one_site_direct_and_another_through_its_group(self):
        m = manager(rules=f"site.test = direct\nother.test = required via {B}")
        a, b, c = item(), item("http://other.test/x"), item("http://third.test/x")
        for n, it in enumerate((a, b, c)):
            m._apply_route(str(n), it)
        self.assertEqual((a["options"]["proxy"], b["options"]["proxy"], c["options"]["proxy"]), ("", B, A))

    def test_required_never_goes_direct_on_failure_retry_or_resume(self):
        pool = ProxyPool([A, B])
        m = manager("required", pool=pool)
        it = item()
        seen = []
        for _ in range(6):  # six failed attempts in a row, every proxy cooling down
            m._apply_route("1", it)
            seen.append(it["options"]["proxy"])
            m._route_result(it, False, "proxy")
        self.assertTrue(all(seen), seen)
        m._apply_route("1", it)  # a resume after a pause keeps the proxy
        self.assertTrue(it["options"]["proxy"])
        it["_route"] = {"proxy": None, "policy": "prefer_direct"}  # a direct route left over from another policy
        it["_route_replan"] = False
        m._apply_route("1", it)
        self.assertTrue(it["options"]["proxy"])

    def test_required_without_a_proxy_refuses_to_start(self):
        m = manager(rules="site.test = required")
        with self.assertRaises(P.ProxyRequiredError):
            m._apply_route("1", item(proxy=""))

    def test_prefer_direct_fails_over_to_the_proxy_and_the_timeline_says_so(self):
        m = manager("prefer_direct")
        it = item()
        m.queue_items["1"] = it
        m._apply_route("1", it)
        self.assertEqual(it["options"]["proxy"], "")
        m._route_result(it, False, "network")
        m._apply_route("1", it)
        self.assertEqual(it["options"]["proxy"], A)
        texts = [e["text"] for e in m.activity.events("1")]
        self.assertEqual(len(texts), 2)
        self.assertIn("direct connection", texts[0])
        self.assertIn("proxy", texts[1])

    def test_prefer_proxy_goes_direct_only_after_every_proxy_failed(self):
        m = manager("prefer_proxy", pool=ProxyPool([A, B]))
        it = item()
        routes = []
        for _ in range(3):
            m._apply_route("1", it)
            routes.append(it["options"]["proxy"])
            m._route_result(it, False, "proxy")
        self.assertEqual(routes, [A, B, ""])

    def test_a_route_change_over_a_partial_ytdlp_file_starts_it_again(self):
        m = manager("prefer_proxy")
        it = item()
        m._apply_route("1", it)
        it["final_downloaded_bytes"] = 1000
        m._route_result(it, False, "proxy")
        m._route_result(it, False, "proxy")
        m._apply_route("1", it)
        self.assertEqual(it["options"]["proxy"], "")
        self.assertIs(it["options"]["continuedl"], False)

    def test_no_password_reaches_the_log_or_timeline(self):
        m = manager("required")
        logs = []
        m.log.connect(logs.append)
        it = item()
        m.queue_items["1"] = it
        m._apply_route("1", it)
        everything = " ".join(logs + [e["text"] for e in m.activity.events("1")])
        self.assertNotIn("s3cret", everything)
        self.assertIn("proxy-a.test", everything)


class NoDirectSocketTests(unittest.TestCase):
    """With a dead proxy the connection attempts go to the proxy and nowhere else."""

    def attempts(self, proxy_option):
        targets = []

        def refuse(address, *args, **kwargs):
            targets.append(address[0])
            raise ConnectionRefusedError("refused")

        opener = NetworkPolicy.from_options({"proxy": proxy_option}).opener()
        with mock.patch.object(socket, "create_connection", refuse):
            with self.assertRaises((urllib.error.URLError, OSError)):
                opener.open("http://target.test/file", timeout=2)
        return targets

    def test_required_only_ever_connects_to_the_proxy(self):
        m = manager("required")
        it = item(proxy="http://deadproxy.test:3128")
        for _ in range(3):
            m._apply_route("1", it)
            self.assertEqual(set(self.attempts(it["options"]["proxy"])), {"deadproxy.test"})
            m._route_result(it, False, "proxy")

    def test_after_failover_the_direct_attempt_goes_to_the_site(self):
        m = manager("prefer_proxy")
        it = item(proxy="http://deadproxy.test:3128")
        m._apply_route("1", it)
        self.assertEqual(set(self.attempts(it["options"]["proxy"])), {"deadproxy.test"})
        m._route_result(it, False, "proxy")
        m._apply_route("1", it)
        self.assertEqual(set(self.attempts(it["options"]["proxy"])), {"target.test"})


if __name__ == "__main__":
    unittest.main()
