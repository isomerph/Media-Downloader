import unittest
from unittest import mock

import _testkit  # noqa: F401
from core.net.ydl_guard import guard_ydl


class FakeYdl:
    def __init__(self):
        self.calls = []

    def urlopen(self, request):
        self.calls.append(request)
        return "ok"


class GuardTests(unittest.TestCase):
    def test_public_page_cannot_reach_internal_hosts(self):
        for target in ("http://127.0.0.1/x", "http://169.254.169.254/latest", "http://[::1]/", "http://10.0.0.5/a"):
            y = guard_ydl(FakeYdl(), "https://8.8.8.8/watch")
            with self.assertRaises(OSError):
                y.urlopen(target)
            self.assertEqual(y.calls, [])

    def test_public_target_passes(self):
        y = guard_ydl(FakeYdl(), "https://8.8.8.8/watch")
        self.assertEqual(y.urlopen("https://1.1.1.1/v.mp4"), "ok")

    def test_lan_origin_is_the_users_choice(self):
        y = guard_ydl(FakeYdl(), "http://192.168.1.5/v")
        self.assertEqual(y.urlopen("http://192.168.1.6/v.mp4"), "ok")

    def test_request_objects_are_checked(self):
        y = guard_ydl(FakeYdl(), "https://8.8.8.8/")
        req = mock.Mock(url="http://127.0.0.1:8080/")
        with self.assertRaises(OSError):
            y.urlopen(req)


if __name__ == "__main__":
    unittest.main()
