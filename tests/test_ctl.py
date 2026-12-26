"""``mdu ctl``: a stable JSON contract for scripts (Q09)."""

import io
import json
import unittest

import _testkit  # noqa: F401
from core.system import ctl
from core.system.integration import ApiClient, ApiRequestError, ApiServer, ApiService
from test_integration import TOKEN, FakeBackend


class FakeApi:
    """Records requests; answers from a table of (method, path) -> value or exception."""

    def __init__(self, answers=None, statuses=None):
        self.answers = answers or {}
        self.statuses = list(statuses or ["Done"])
        self.requests = []

    def request(self, method, path, body=None, timeout=None):
        self.requests.append((method, path, body))
        if (method, path) in self.answers:
            answer = self.answers[(method, path)]
            if isinstance(answer, Exception):
                raise answer
            return answer
        if path.startswith("/downloads/") and method == "GET" and "/" not in path[len("/downloads/") :]:
            status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return {"id": path.rsplit("/", 1)[1], "status": status}
        answer = self.answers.get((method, path), {"ok": True})
        if isinstance(answer, Exception):
            raise answer
        return answer


def run(argv, api):
    out = io.StringIO()
    code = ctl.ctl_main(argv, api=api, out=out)
    lines = out.getvalue().splitlines()
    return code, [json.loads(line) for line in lines]


class EnvelopeTests(unittest.TestCase):
    def test_success_has_the_documented_shape_and_one_document(self):
        code, docs = run(["status"], FakeApi({("GET", "/status"): {"version": "1", "queued": 2}}))
        self.assertEqual(code, 0)
        self.assertEqual(
            docs, [{"schema": 1, "ok": True, "command": "status", "result": {"version": "1", "queued": 2}}]
        )

    def test_stats_and_show_window(self):
        api = FakeApi({("GET", "/stats"): {"speed_bytes_per_second": 0}, ("POST", "/window/show"): {"shown": True}})
        self.assertEqual(run(["stats"], api)[0], 0)
        self.assertEqual(run(["show-window"], api)[0], 0)
        refused = FakeApi({("POST", "/window/show"): ApiRequestError("API returned 501: no window", 501)})
        self.assertEqual(run(["show-window"], refused)[0], 1)

    def test_project_commands(self):
        api = FakeApi(
            {
                ("GET", "/grab/projects"): {"projects": []},
                ("GET", "/grab/projects/3?limit=500&kind=video"): {"total": 0, "links": []},
                ("POST", "/grab/projects/3/run"): {"found": 0, "new": 0, "gone": 0},
            }
        )
        for argv in (["projects"], ["project", "3", "--kind", "video"], ["project-run", "3"]):
            code, docs = run(argv, api)
            self.assertEqual((code, docs[0]["ok"]), (0, True), argv)
        self.assertEqual(run(["project", "abc"], FakeApi())[0], 2)

    def test_usage_errors_are_json_and_exit_2(self):
        for argv in ([], ["nope"], ["add"], ["queue", "explode"], ["wait"]):
            code, docs = run(argv, FakeApi())
            self.assertEqual(code, 2, argv)
            self.assertEqual(len(docs), 1)
            self.assertFalse(docs[0]["ok"])
            self.assertEqual(docs[0]["error"]["code"], "usage")

    def test_api_errors_map_to_codes_and_exit_statuses(self):
        cases = [
            (ApiRequestError("API returned 404: no such download", 404), "not_found", 1),
            (ApiRequestError("API returned 401: bad token", 401), "unauthorized", 4),
            (ApiRequestError("API returned 429: slow down", 429), "rate_limited", 1),
            (ApiRequestError("API returned 400: bad", 400), "bad_request", 1),
            (ApiRequestError("API returned 500: oops", 500), "server_error", 1),
            (ApiRequestError("Media Downloader is not reachable.", None), "unreachable", 4),
        ]
        for exc, error_code, exit_code in cases:
            code, docs = run(["get", "a1"], FakeApi({("GET", "/downloads/a1"): exc}))
            self.assertEqual((code, docs[0]["error"]["code"]), (exit_code, error_code), str(exc))
            self.assertFalse(docs[0]["ok"])

    def test_a_missing_token_is_reported_without_touching_the_network(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"MDU_API_TOKEN": ""}), mock.patch.object(ctl, "_read_token", return_value=""):
            out = io.StringIO()
            code = ctl.ctl_main(["status"], out=out)
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(out.getvalue())["error"]["code"], "unauthorized")

    def test_ids_are_quoted_into_paths(self):
        api = FakeApi()
        run(["pause", "../x?y"], api)
        self.assertEqual(api.requests[0][:2], ("POST", "/downloads/..%2Fx%3Fy/pause"))


class CommandTests(unittest.TestCase):
    def test_add_returns_the_operation_ids_and_the_rejections(self):
        entries = [
            {"id": "a1", "status": "Queued", "url": "https://x.test/a"},
            {"url": "ftp://bad", "status": "Rejected", "error": "Not a valid http(s) link"},
            {"id": "a2", "status": "Queued", "url": "https://x.test/b"},
        ]
        api = FakeApi({("POST", "/downloads"): entries})
        code, docs = run(["add", "https://x.test/a", "ftp://bad", "https://x.test/b", "--folder", "F"], api)
        self.assertEqual(code, 0)
        result = docs[0]["result"]
        self.assertEqual(result["ids"], ["a1", "a2"])
        self.assertEqual(len(result["rejected"]), 1)
        self.assertEqual(
            api.requests[0][2], {"urls": ["https://x.test/a", "ftp://bad", "https://x.test/b"], "folder": "F"}
        )

    def test_add_where_everything_is_rejected_exits_1(self):
        api = FakeApi({("POST", "/downloads"): [{"url": "x", "status": "Rejected", "error": "no"}]})
        code, docs = run(["add", "x"], api)
        self.assertEqual((code, docs[0]["result"]["ids"]), (1, []))

    def test_add_with_wait_waits_for_the_new_ids(self):
        api = FakeApi({("POST", "/downloads"): [{"id": "a1", "status": "Queued"}]}, statuses=["Downloading", "Done"])
        code, docs = run(["add", "https://x.test/a", "--wait", "--timeout", "30"], api)
        self.assertEqual(code, 0)
        self.assertTrue(docs[0]["result"]["wait"]["all_done"])

    def test_the_other_commands_hit_the_right_routes(self):
        api = FakeApi()
        for argv in (
            ["list", "--status", "Failed"],
            ["explain", "a1"],
            ["activity", "a1"],
            ["resume", "a1"],
            ["cancel", "a1"],
            ["retry", "a1"],
            ["remove", "a1"],
            ["queue", "retry-failed"],
            ["history", "--query", "cat video", "--limit", "5"],
        ):
            self.assertEqual(run(argv, api)[0], 0, argv)
        self.assertEqual(
            [(m, p) for m, p, _b in api.requests],
            [
                ("GET", "/downloads?status=Failed"),
                ("GET", "/downloads/a1/explain"),
                ("GET", "/downloads/a1/activity"),
                ("POST", "/downloads/a1/resume"),
                ("POST", "/downloads/a1/cancel"),
                ("POST", "/downloads/a1/retry"),
                ("DELETE", "/downloads/a1"),
                ("POST", "/queue/retry-failed"),
                ("GET", "/history?q=cat%20video&limit=5"),
            ],
        )


class WaitTests(unittest.TestCase):
    def test_exit_0_when_everything_is_done(self):
        code, docs = run(["wait", "a1", "a2"], FakeApi(statuses=["Done"]))
        self.assertEqual(code, 0)
        self.assertTrue(docs[0]["result"]["all_done"])

    def test_exit_1_when_a_download_failed_even_if_the_others_are_still_running(self):
        class Mixed(FakeApi):
            def request(self, method, path, body=None):
                status = "Failed" if path.endswith("bad") else "Downloading"
                return {"id": path.rsplit("/", 1)[1], "status": status}

        code, docs = run(["wait", "bad", "good", "--timeout", "1"], Mixed())
        self.assertEqual(code, 1)
        self.assertEqual(docs[0]["result"]["items"][0]["status"], "Failed")

    def test_exit_3_on_timeout_and_the_state_is_reported(self):
        clock = [0.0]

        def now():
            return clock[0]

        def nap(seconds):
            clock[0] += seconds

        result = ctl.wait_many(FakeApi(statuses=["Downloading"]), ["a1"], 5, sleep=nap, clock=now)
        self.assertTrue(result["timed_out"])
        self.assertFalse(result["all_done"])
        self.assertEqual(ctl._wait_exit(result), 3)

    def test_the_shared_limit_covers_all_ids(self):
        clock = [0.0]

        def now():
            return clock[0]

        def nap(seconds):
            clock[0] += seconds

        ctl.wait_many(FakeApi(statuses=["Downloading"]), ["a", "b", "c"], 6, sleep=nap, clock=now)
        self.assertLessEqual(clock[0], 8.0)  # not 3 x 6 seconds


class RealServerTests(unittest.TestCase):
    """The same commands against the real HTTP service, so the contract is not only tested against a fake."""

    def test_round_trip(self):
        server = ApiServer(ApiService(FakeBackend(), TOKEN), port=0)
        port = server.start()
        self.addCleanup(server.stop)
        api = ApiClient(f"http://127.0.0.1:{port}", TOKEN, client="ctl")
        code, docs = run(["status"], api)
        self.assertEqual((code, docs[0]["ok"]), (0, True))
        code, docs = run(["list"], api)
        self.assertEqual(code, 0)
        code, docs = run(["get", "item2"], api)
        self.assertEqual(docs[0]["result"]["status"], "Failed")
        code, docs = run(["wait", "item2", "--timeout", "2"], api)
        self.assertEqual(code, 1)  # item2 is Failed
        code, docs = run(["get", "nope"], api)
        self.assertEqual((code, docs[0]["error"]["code"]), (1, "not_found"))
        bad = ApiClient(f"http://127.0.0.1:{port}", "wrong" * 8, client="ctl")
        code, docs = run(["status"], bad)
        self.assertEqual((code, docs[0]["error"]["code"]), (4, "unauthorized"))

    def test_unreachable_app(self):
        api = ApiClient("http://127.0.0.1:9", TOKEN, timeout=1.0, client="ctl")
        code, docs = run(["status"], api)
        self.assertEqual((code, docs[0]["error"]["code"]), (4, "unreachable"))


if __name__ == "__main__":
    unittest.main()
