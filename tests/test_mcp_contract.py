"""Contract for every MCP tool: a valid definition, a working route, errors reported to the model, documented."""

import json
import re
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from core.system import integration as mcp
from core.system.integration import ApiRequestError, ApiService
from test_integration import GOOD, TOKEN, FakeBackend

# The smallest valid arguments for each tool.
MINIMAL = {
    "add_downloads": {"urls": ["https://example.com/a.zip"]},
    "get_download": {"id": "a1"},
    "pause_download": {"id": "a1"},
    "resume_download": {"id": "a1"},
    "cancel_download": {"id": "a1"},
    "retry_download": {"id": "a1"},
    "remove_download": {"id": "a1"},
    "wait_for_download": {"id": "a1", "timeout_seconds": 1},
    "explain_download": {"id": "a1"},
    "download_activity": {"id": "a1"},
    "get_grab_project": {"id": 1},
    "run_grab_project": {"id": 1},
    "queue_control": {"action": "pause"},
    "search_history": {"query": "x"},
}


class RecordingApi:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def request(self, method, path, body=None, timeout=None):
        self.calls.append((method, path))
        if self.error:
            raise self.error
        return {"id": "a1", "status": "Done"}


class ToolDefinitionTests(unittest.TestCase):
    def test_names_are_unique_and_snake_case(self):
        names = [t["name"] for t in mcp.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertRegex(name, r"^[a-z][a-z0-9_]*$")

    def test_every_tool_has_a_description_and_an_object_schema(self):
        for tool in mcp.TOOLS:
            with self.subTest(tool=tool["name"]):
                self.assertGreater(len(tool["description"]), 15)
                schema = tool["inputSchema"]
                self.assertEqual(schema["type"], "object")
                props = schema["properties"]
                self.assertIsInstance(props, dict)
                self.assertTrue(set(schema.get("required", [])) <= set(props))
                for prop in props.values():
                    self.assertIn("type", prop)
                json.dumps(tool)  # must serialise

    def test_tools_list_returns_the_same_definitions(self):
        reply = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, RecordingApi())
        self.assertEqual(reply["result"]["tools"], mcp.TOOLS)

    def test_every_tool_is_documented(self):
        docs = (Path(__file__).resolve().parent.parent / "docs" / "API.md").read_text(encoding="utf-8")
        for tool in mcp.TOOLS:
            self.assertIn(f"`{tool['name']}`", docs, f"{tool['name']} is missing from docs/API.md")


class ToolCallTests(unittest.TestCase):
    def test_minimal_arguments_cover_every_tool(self):
        names = {t["name"] for t in mcp.TOOLS}
        needs = {t["name"] for t in mcp.TOOLS if t["inputSchema"].get("required")}
        self.assertTrue(needs <= set(MINIMAL), f"add minimal arguments for: {sorted(needs - set(MINIMAL))}")
        self.assertTrue(set(MINIMAL) <= names, f"unknown tools in MINIMAL: {sorted(set(MINIMAL) - names)}")

    def test_every_tool_reaches_a_route_and_answers(self):
        for tool in mcp.TOOLS:
            name = tool["name"]
            with self.subTest(tool=name):
                api = RecordingApi()
                reply = mcp.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": MINIMAL.get(name, {})},
                    },
                    api,
                )
                self.assertEqual(reply["id"], 7)
                self.assertFalse(reply["result"]["isError"], reply)
                json.loads(reply["result"]["content"][0]["text"])
                self.assertTrue(api.calls or name == "wait_for_download")

    def test_missing_required_arguments_are_an_error_for_the_model_not_a_crash(self):
        for tool in mcp.TOOLS:
            required = tool["inputSchema"].get("required")
            if not required or tool["name"] in ("add_downloads", "search_history", "queue_control"):
                continue
            with self.subTest(tool=tool["name"]):
                reply = mcp.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": tool["name"], "arguments": {}},
                    },
                    RecordingApi(),
                )
                self.assertIn("result", reply)  # a protocol error would be under "error"
                self.assertEqual(reply["result"]["content"][0]["type"], "text")

    def test_unknown_tool_and_bad_arguments_are_protocol_errors(self):
        call = lambda params: mcp.handle_message(  # noqa: E731
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}, RecordingApi()
        )
        self.assertEqual(call({"name": "format_disk", "arguments": {}})["error"]["code"], -32602)
        self.assertEqual(call({"name": "get_stats", "arguments": []})["error"]["code"], -32602)


class AppAbsentTests(unittest.TestCase):
    """The stdio server must still start, list its tools and explain a missing app instead of crashing."""

    def test_unreachable_app_is_a_tool_error_with_a_hint(self):
        err = ApiRequestError(
            "Media Downloader is not reachable. Open the app and enable Local API in Settings. (x)", None
        )
        reply = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_stats", "arguments": {}}},
            RecordingApi(err),
        )
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("not reachable", reply["result"]["content"][0]["text"])

    def test_missing_token_gets_a_hint(self):
        err = ApiRequestError("API returned 401: Missing or invalid token", 401)
        reply = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_stats", "arguments": {}}},
            RecordingApi(err),
        )
        self.assertIn("MDU_API_TOKEN", reply["result"]["content"][0]["text"])

    def test_initialize_and_list_work_without_the_app(self):
        dead = RecordingApi(ApiRequestError("not reachable", None))
        init = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, dead)
        self.assertIn("serverInfo", init["result"])
        self.assertEqual(dead.calls, [])  # nothing asked of the app


class StatsAndWindowRouteTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.service = ApiService(self.backend, TOKEN)

    def call(self, method, path, headers=None):
        return self.service.handle(method, "/v1" + path, headers or GOOD, b"")

    def test_stats_sums_the_speed_of_running_downloads(self):
        items = self.backend.mgr.queue_items
        items.clear()
        items["a"] = {"status": "Downloading", "title": "A", "speed": 1000.0, "eta": 5}
        items["b"] = {"status": "Downloading", "title": "B", "speed": float("nan")}
        items["c"] = {"status": "Queued", "title": "C", "speed": 999}
        items["d"] = {"status": "Downloading", "title": "D", "speed": "fast"}
        status, body = self.call("GET", "/stats")
        self.assertEqual(status, 200)
        self.assertEqual(body["speed_bytes_per_second"], 1000.0)
        self.assertEqual([a["id"] for a in body["active"]], ["a", "b", "d"])
        self.assertIn("counts", body)

    def test_show_window_without_a_window_is_501(self):
        self.assertEqual(self.call("POST", "/window/show")[0], 501)

    def test_show_window_with_a_window(self):
        shown = []
        self.backend.show_window = lambda: shown.append(1) or True
        self.assertEqual(self.call("POST", "/window/show"), (200, {"shown": True}))
        self.assertEqual(shown, [1])

    def test_both_need_the_token(self):
        self.assertEqual(self.call("GET", "/stats", {"host": GOOD["host"]})[0], 401)
        self.assertEqual(self.call("POST", "/window/show", {"host": GOOD["host"]})[0], 401)

    def test_a_paired_phone_may_read_stats_but_not_raise_the_window(self):
        from core.net.pairing import device_allowed, read_only_allowed

        self.assertTrue(device_allowed("GET", "/stats") and read_only_allowed("GET", "/stats"))
        self.assertFalse(device_allowed("POST", "/window/show"))
        self.assertTrue(re.fullmatch(r"[a-z_]+", "get_stats"))


if __name__ == "__main__":
    unittest.main()
