"""MCP tools added for Q08: wait_for_download, explain_download, download_activity."""

import unittest

import _testkit  # noqa: F401
from core.system import integration as mcp


class FakeApi:
    """Answers GET /downloads/<id> from a script of statuses; records every request."""

    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.requests = []

    def request(self, method, path, body=None):
        self.requests.append((method, path))
        if path.endswith("/explain"):
            return {"reason": "r"}
        if path.endswith("/activity"):
            return {"events": []}
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return {"id": "a1", "status": status}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class WaitTests(unittest.TestCase):
    def wait(self, statuses, timeout, poll=1.0):
        api, clock = FakeApi(statuses), Clock()
        result = mcp.wait_for_download(api, "a1", timeout, poll, clock.sleep, clock)
        return result, api, clock

    def test_returns_as_soon_as_the_download_finishes(self):
        result, api, clock = self.wait(["Downloading", "Downloading", "Done"], timeout=30)
        self.assertEqual(result["status"], "Done")
        self.assertFalse(result["timed_out"])
        self.assertEqual(len(api.requests), 3)
        self.assertEqual(clock.now, 2.0)

    def test_failed_and_canceled_also_end_the_wait(self):
        for status in ("Failed", "Canceled"):
            result, _api, _clock = self.wait([status], timeout=30)
            self.assertEqual(result["status"], status)
            self.assertFalse(result["timed_out"])

    def test_gives_up_at_the_limit_and_says_so(self):
        result, api, clock = self.wait(["Downloading"], timeout=5)
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["status"], "Downloading")
        self.assertEqual(clock.now, 5.0)  # never sleeps past the deadline
        self.assertLessEqual(len(api.requests), 7)

    def test_the_limit_is_capped_and_has_a_floor(self):
        _r, _a, clock = self.wait(["Downloading"], timeout=10**6, poll=100.0)
        self.assertEqual(clock.now, float(mcp.WAIT_MAX_SECONDS))
        _r, _a, clock = self.wait(["Downloading"], timeout=0, poll=100.0)
        self.assertEqual(clock.now, 1.0)

    def test_the_id_is_quoted_into_the_path(self):
        api, clock = FakeApi(["Done"]), Clock()
        mcp.wait_for_download(api, "../x?y", 5, 1.0, clock.sleep, clock)
        self.assertEqual(api.requests[0], ("GET", "/downloads/..%2Fx%3Fy"))


class ToolListTests(unittest.TestCase):
    def test_new_tools_are_listed_and_dispatched(self):
        names = {t["name"] for t in mcp.TOOLS}
        self.assertLessEqual({"wait_for_download", "explain_download", "download_activity"}, names)
        api = FakeApi(["Done"])
        self.assertEqual(mcp.call_tool(api, "explain_download", {"id": "a1"}), {"reason": "r"})
        self.assertEqual(api.requests[-1], ("GET", "/downloads/a1/explain"))
        mcp.call_tool(api, "download_activity", {"id": "a1"})
        self.assertEqual(api.requests[-1], ("GET", "/downloads/a1/activity"))
        self.assertTrue(mcp.call_tool(api, "wait_for_download", {"id": "a1", "timeout_seconds": 5})["status"] == "Done")

    def test_a_bad_timeout_is_reported_not_crashed(self):
        with self.assertRaisesRegex(RuntimeError, "timeout_seconds"):
            mcp.call_tool(FakeApi(["Done"]), "wait_for_download", {"id": "a1", "timeout_seconds": "soon"})

    def test_through_the_json_rpc_layer_a_failure_is_an_error_result(self):
        class Down:
            def request(self, *a, **k):
                raise RuntimeError("Media Downloader is not reachable.")

        out = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "wait_for_download", "arguments": {"id": "a"}},
            },
            Down(),
        )
        self.assertTrue(out["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
