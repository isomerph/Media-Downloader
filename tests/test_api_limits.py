"""Per-client limits on the local API (core/net/api_limits.py) and how the API behaves while it is shut down."""

import http.client
import json
import socket
import threading
import time
import unittest

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core.net import api_limits
from core.net.api_limits import Limits, RateLimiter, clean_limits
from core.system.integration import ApiServer, ApiService
from test_integration import GOOD, TOKEN, FakeBackend


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class RateLimiterTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.rate = RateLimiter(self.clock)

    def test_allows_up_to_the_limit_then_says_how_long_to_wait(self):
        for _ in range(3):
            self.assertEqual(self.rate.take("a", "requests", 1, 3), 0.0)
        wait = self.rate.take("a", "requests", 1, 3)
        self.assertGreater(wait, 0)
        self.assertLessEqual(wait, 60.0)

    def test_a_refused_call_is_not_counted(self):
        self.assertEqual(self.rate.take("a", "r", 2, 2), 0.0)
        for _ in range(5):
            self.assertGreater(self.rate.take("a", "r", 1, 2), 0)
        self.clock.now += 60.1
        self.assertEqual(self.rate.take("a", "r", 2, 2), 0.0)  # all of it is free again after a minute

    def test_the_wait_ends_when_enough_old_events_age_out(self):
        self.rate.take("a", "r", 1, 2)
        self.clock.now += 30
        self.rate.take("a", "r", 1, 2)
        wait = self.rate.take("a", "r", 1, 2)
        self.assertAlmostEqual(wait, 30.0, delta=0.5)  # the first event leaves the window in 30 s
        self.clock.now += wait + 0.01
        self.assertEqual(self.rate.take("a", "r", 1, 2), 0.0)

    def test_zero_means_unlimited(self):
        for _ in range(1000):
            self.assertEqual(self.rate.take("a", "r", 50, 0), 0.0)

    def test_more_than_the_whole_limit_in_one_go_is_refused_for_a_full_window(self):
        self.assertEqual(self.rate.take("a", "urls", 201, 200), api_limits.WINDOW_SECONDS)

    def test_clients_and_kinds_are_counted_separately(self):
        self.assertEqual(self.rate.take("a", "r", 1, 1), 0.0)
        self.assertGreater(self.rate.take("a", "r", 1, 1), 0)
        self.assertEqual(self.rate.take("b", "r", 1, 1), 0.0)
        self.assertEqual(self.rate.take("a", "other", 1, 1), 0.0)

    def test_the_table_of_clients_does_not_grow_without_bound(self):
        for i in range(api_limits.MAX_CLIENTS_TRACKED * 3):
            self.clock.now += 0.001
            self.rate.take(f"c{i}", "r", 1, 10)
        self.assertLessEqual(len(self.rate._last_seen), api_limits.MAX_CLIENTS_TRACKED)
        self.assertLessEqual(len({k[0] for k in self.rate._events}), api_limits.MAX_CLIENTS_TRACKED)


class CleanLimitsTests(unittest.TestCase):
    def test_defaults_when_nothing_is_set(self):
        self.assertEqual(clean_limits(None), api_limits.DEFAULTS)
        self.assertEqual(clean_limits("junk"), api_limits.DEFAULTS)

    def test_a_paired_device_is_limited_harder_than_the_main_token_by_default(self):
        full, device = api_limits.DEFAULTS["full"], api_limits.DEFAULTS["device"]
        for name in full.as_dict():
            self.assertLess(getattr(device, name), getattr(full, name), name)

    def test_valid_values_are_taken_and_bad_ones_keep_their_default(self):
        got = clean_limits({"device": {"requests_per_minute": 5, "urls_per_minute": -1, "max_queued": True, "x": 1}})
        self.assertEqual(got["device"].requests_per_minute, 5)
        self.assertEqual(got["device"].urls_per_minute, api_limits.DEFAULTS["device"].urls_per_minute)
        self.assertEqual(got["device"].max_queued, api_limits.DEFAULTS["device"].max_queued)
        self.assertEqual(got["full"], api_limits.DEFAULTS["full"])

    def test_settings_validation_keeps_the_shape(self):
        from core.base import validate_settings

        saved = validate_settings({"api_limits": {"full": {"requests_per_minute": 7}, "device": "bad"}})["api_limits"]
        self.assertEqual(saved["full"]["requests_per_minute"], 7)
        self.assertEqual(saved["device"], api_limits.DEFAULTS["device"].as_dict())
        self.assertEqual(validate_settings({})["api_limits"]["full"], api_limits.DEFAULTS["full"].as_dict())


class ServiceLimitTests(unittest.TestCase):
    def make(self, **limits):
        self.backend = FakeBackend()
        full = Limits(**{**api_limits.DEFAULTS["full"].as_dict(), **limits})
        self.service = ApiService(self.backend, TOKEN, limits={"full": full, "device": api_limits.DEFAULTS["device"]})
        self.service.rate = RateLimiter(Clock())
        return self.service

    def call(self, method, path, body=None, headers=None):
        raw = json.dumps(body).encode() if body is not None else b""
        return self.service.handle(method, path, headers or GOOD, raw)

    def test_requests_per_minute(self):
        self.make(requests_per_minute=3)
        for _ in range(3):
            self.assertEqual(self.call("GET", "/v1/status")[0], 200)
        status, payload = self.call("GET", "/v1/status")
        self.assertEqual(status, 429)
        self.assertGreaterEqual(payload["retry_after"], 1)

    def test_health_and_unauthenticated_calls_use_no_allowance(self):
        self.make(requests_per_minute=2)
        for _ in range(20):
            self.assertEqual(self.call("GET", "/v1/health")[0], 200)
            self.assertEqual(self.call("GET", "/v1/status", headers={"host": "127.0.0.1"})[0], 401)
        self.assertEqual(self.call("GET", "/v1/status")[0], 200)

    def test_links_per_minute_counts_every_link_not_every_request(self):
        self.make(urls_per_minute=5)
        batch = [f"https://example.com/{i}" for i in range(3)]
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": batch})[0], 200)
        status, payload = self.call("POST", "/v1/downloads", {"urls": batch})
        self.assertEqual(status, 429)
        self.assertIn("links", payload["error"])
        self.assertEqual(len(self.backend.added), 1, "a refused request must add nothing")

    def test_a_refused_batch_leaves_room_for_a_smaller_one(self):
        self.make(urls_per_minute=5)
        self.call("POST", "/v1/downloads", {"urls": [f"https://example.com/{i}" for i in range(3)]})
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": [f"https://example.com/x{i}" for i in range(4)]})[0], 429
        )
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": ["https://example.com/y", "https://example.com/z"]})[0], 200
        )

    def test_the_queue_cap(self):
        self.make(max_queued=3)
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": ["https://a.example/1", "https://a.example/2"]})[0], 200
        )
        status, payload = self.call("POST", "/v1/downloads", {"urls": ["https://a.example/3", "https://a.example/4"]})
        self.assertEqual(status, 429)
        self.assertIn("at most 3", payload["error"])
        for finished in ("item1", "item3"):  # finished items no longer count
            self.backend.mgr.queue_items[finished]["status"] = "Done"
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": ["https://a.example/3", "https://a.example/4"]})[0], 200
        )

    def test_torrent_additions_and_history_searches_are_limited_separately(self):
        self.make(expensive_per_minute=2)
        magnet = "magnet:?xt=urn:btih:" + "a" * 40
        self.assertEqual(self.call("GET", "/v1/history?q=one")[0], 200)
        self.assertEqual(self.call("GET", "/v1/history?q=two")[0], 200)
        self.assertEqual(self.call("GET", "/v1/history?q=three")[0], 429)
        self.assertEqual(self.call("GET", "/v1/history")[0], 200, "a plain listing is not an expensive operation")
        status, _ = self.call("POST", "/v1/downloads", {"urls": [magnet, magnet, magnet]})
        self.assertEqual(status, 429)

    def test_a_paired_device_is_counted_on_its_own_and_with_its_own_limits(self):
        from core.net.pairing import PairingBook

        book = PairingBook()
        device_a, device_b = book.create(), book.create()
        backend = FakeBackend()
        limits = {"full": api_limits.DEFAULTS["full"], "device": Limits(2, 100, 5, 50)}
        service = ApiService(backend, TOKEN, pairing=book, limits=limits)

        def as_device(token):
            return service.handle("GET", "/v1/status", {"host": "127.0.0.1", "authorization": f"Bearer {token}"})[0]

        self.assertEqual([as_device(device_a) for _ in range(3)], [200, 200, 429])
        self.assertEqual(as_device(device_b), 200, "another device has its own allowance")
        self.assertEqual(service.handle("GET", "/v1/status", GOOD)[0], 200, "the main token is not affected")

    def test_unlimited_limits_change_nothing(self):
        self.make(requests_per_minute=0, urls_per_minute=0, max_queued=0, expensive_per_minute=0)
        for _ in range(50):
            self.assertEqual(self.call("GET", "/v1/status")[0], 200)


class LocalLinkPolicyTests(unittest.TestCase):
    """Phones and the browser extension may not send links that point inside this network; the desktop side may."""

    LOCAL = ["http://127.0.0.1:8080/a.zip", "http://192.168.1.5/file.zip", "http://10.0.0.2/x", "http://[::1]/x"]

    def service(self, allow=False):
        from core.net.pairing import PairingBook

        book = PairingBook()
        self.device = book.create()
        return ApiService(FakeBackend(), TOKEN, pairing=book, allow_local_links=allow)

    def post(self, service, urls, token=TOKEN, extra=None):
        headers = {"host": "127.0.0.1", "authorization": f"Bearer {token}", "content-type": "application/json"}
        headers.update(extra or {})
        return service.handle("POST", "/v1/downloads", headers, json.dumps({"urls": urls}).encode())[0]

    def test_a_device_cannot_send_local_links(self):
        service = self.service()
        for url in self.LOCAL:
            self.assertEqual(self.post(service, [url], self.device), 403, url)

    def test_one_local_link_among_good_ones_refuses_the_whole_request(self):
        service = self.service()
        self.assertEqual(self.post(service, ["http://192.168.1.5/x"] + ["http://93.184.216.34/a"], self.device), 403)

    def test_the_extension_cannot_either(self):
        service = self.service()
        self.assertEqual(self.post(service, [self.LOCAL[0]], extra={"x-mdu-client": "extension"}), 403)

    def test_the_main_token_can(self):
        self.assertEqual(self.post(self.service(), [self.LOCAL[0]]), 200)

    def test_the_setting_lifts_it_and_a_function_takes_effect_at_once(self):
        flag = [False]
        service = self.service(allow=lambda: flag[0])
        self.assertEqual(self.post(service, [self.LOCAL[1]], self.device), 403)
        flag[0] = True
        self.assertEqual(self.post(service, [self.LOCAL[1]], self.device), 200)

    def test_public_links_from_a_device_still_work(self):
        self.assertEqual(self.post(self.service(), ["http://93.184.216.34/a.zip"], self.device), 200)


class OverTheWireTests(unittest.TestCase):
    def start(self, service=None, drain=1.0):
        server = ApiServer(service or ApiService(FakeBackend(), TOKEN), port=0)
        server.DRAIN_SECONDS = drain
        server.start()
        self.addCleanup(server.stop)
        return server

    def test_a_refused_request_carries_a_retry_after_header(self):
        service = ApiService(
            FakeBackend(),
            TOKEN,
            limits={"full": Limits(1, 100, 10, 100), "device": api_limits.DEFAULTS["device"]},
        )
        server = self.start(service)
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        self.addCleanup(conn.close)
        headers = {"Authorization": f"Bearer {TOKEN}"}
        conn.request("GET", "/v1/status", headers=headers)
        self.assertEqual(conn.getresponse().read() and 200, 200)
        conn.request("GET", "/v1/status", headers=headers)
        response = conn.getresponse()
        body = json.loads(response.read())
        self.assertEqual(response.status, 429)
        self.assertGreaterEqual(int(response.getheader("Retry-After")), 1)
        self.assertEqual(body["retry_after"], int(response.getheader("Retry-After")))

    def test_stop_does_not_wait_for_a_client_that_holds_a_connection_open_and_says_nothing(self):
        server = self.start()
        idle = socket.create_connection(("127.0.0.1", server.port), timeout=5)
        self.addCleanup(idle.close)
        time.sleep(0.2)
        done = threading.Event()
        started = time.monotonic()
        threading.Thread(target=lambda: (server.stop(), done.set()), daemon=True).start()
        self.assertTrue(done.wait(8), "stop() waited for an idle connection")
        self.assertLess(time.monotonic() - started, 8)

    def test_a_request_that_finishes_inside_the_drain_time_gets_its_answer(self):
        release = threading.Event()

        class Slow(FakeBackend):
            def add_urls(self, *args, **kwargs):
                release.wait(5)
                return super().add_urls(*args, **kwargs)

        server = self.start(ApiService(Slow(), TOKEN), drain=5.0)
        result = {}

        def post():
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
            conn.request(
                "POST",
                "/v1/downloads",
                body=b'{"urls":["https://example.com/a"]}',
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            response = conn.getresponse()
            result["status"] = response.status
            conn.close()

        client = threading.Thread(target=post, daemon=True)
        client.start()
        time.sleep(0.4)
        stopper = threading.Thread(target=server.stop, daemon=True)
        stopper.start()
        time.sleep(0.4)
        release.set()  # finishes while stop() is draining
        client.join(8)
        stopper.join(8)
        self.assertEqual(result.get("status"), 200)

    def test_stop_from_the_gui_thread_does_not_hang_on_a_request_waiting_for_that_thread(self):
        gui_free = threading.Event()
        waiting = threading.Event()

        class NeedsGui(FakeBackend):
            def add_urls(self, *args, **kwargs):
                waiting.set()
                gui_free.wait(10)  # like GuiInvoker: blocked until the GUI thread is free again
                return super().add_urls(*args, **kwargs)

        server = self.start(ApiService(NeedsGui(), TOKEN), drain=0.5)

        def post():
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
            try:
                conn.request(
                    "POST",
                    "/v1/downloads",
                    body=b'{"urls":["https://example.com/a"]}',
                    headers={"Authorization": f"Bearer {TOKEN}"},
                )
                conn.getresponse().read()
            except OSError:
                pass
            finally:
                conn.close()

        client = threading.Thread(target=post, daemon=True)
        client.start()
        self.assertTrue(waiting.wait(5))
        started = time.monotonic()
        server.stop()  # plays the GUI thread: it cannot serve the waiting request while it is in here
        self.assertLess(time.monotonic() - started, 5)
        gui_free.set()
        client.join(8)


if __name__ == "__main__":
    unittest.main()
