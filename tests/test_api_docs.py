"""The route table in docs/API.md must match the routes the service really answers (R17)."""

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
from core.system.integration import ApiService
from test_integration import GOOD, TOKEN, FakeBackend

API_MD = Path(__file__).resolve().parent.parent / "docs" / "API.md"
METHODS = ("GET", "POST", "PUT", "DELETE")

# Routes the service handles that the table does not list on purpose, with the reason.
INTERNAL = {
    ("GET", "/v1/pair"): "pairing is documented in its own section, not in the route table",
    ("POST", "/v1/pair"): "pairing is documented in its own section, not in the route table",
    ("DELETE", "/v1/pair"): "pairing is documented in its own section, not in the route table",
    ("DELETE", "/v1/pair/{id}"): "pairing is documented in its own section, not in the route table",
}
# Every (method, path) that ApiService._dispatch / _torrents / the pairing branch of _handle answers. Keep in step
# with those functions (src/core/system/integration.py); the test below fails when the doc and this list disagree.
HANDLED = {
    ("GET", "/v1/health"),
    ("GET", "/v1/status"),
    ("GET", "/v1/downloads"),
    ("POST", "/v1/downloads"),
    ("GET", "/v1/downloads/{id}"),
    ("POST", "/v1/downloads/{id}/pause"),
    ("POST", "/v1/downloads/{id}/resume"),
    ("POST", "/v1/downloads/{id}/cancel"),
    ("POST", "/v1/downloads/{id}/retry"),
    ("GET", "/v1/downloads/{id}/activity"),
    ("GET", "/v1/downloads/{id}/explain"),
    ("DELETE", "/v1/downloads/{id}"),
    ("POST", "/v1/queue/pause"),
    ("POST", "/v1/queue/resume"),
    ("POST", "/v1/queue/cancel"),
    ("POST", "/v1/queue/retry-failed"),
    ("GET", "/v1/queues"),
    ("PUT", "/v1/queues"),
    ("GET", "/v1/history"),
    ("GET", "/v1/stats"),
    ("POST", "/v1/window/show"),
    ("GET", "/v1/grab/projects"),
    ("GET", "/v1/grab/projects/{id}"),
    ("POST", "/v1/grab/projects/{id}/run"),
    ("GET", "/v1/torrents"),
    ("POST", "/v1/torrents"),
    ("GET", "/v1/torrents/{id}"),
    ("DELETE", "/v1/torrents/{id}"),
    ("POST", "/v1/torrents/{id}/{action}"),
    ("GET", "/v1/torrents/settings"),
    ("PUT", "/v1/torrents/settings"),
} | set(INTERNAL)

_ROUTE = re.compile(r"(?:(GET|POST|PUT|DELETE)\s+)?(/v1/[^\s`?]*|[a-z][a-z-]*)")


def parse_table(markdown: str) -> set[tuple[str, str]]:
    """Every (method, path) named in a table row whose first cell starts with a code span.

    A cell can hold several routes separated by `` · ``; a bare word after a route (``resume``) is another action on
    the same path prefix (``POST /v1/queue/pause · resume`` means ``/v1/queue/resume``). ``?query`` parts are dropped."""
    found: set[tuple[str, str]] = set()
    for line in markdown.splitlines():
        if not line.startswith("| `"):
            continue
        first_cell = line.split("|")[1]
        parts = [p.strip().strip("`").strip() for p in first_cell.split("·")]
        method = base = None
        for part in parts:
            m = _ROUTE.fullmatch(part.split("?")[0].strip())
            if not m:
                continue
            verb, target = m.groups()
            if target.startswith("/v1/"):
                method = verb or method
                base = target
                found.add((method or "GET", target))
            elif base and method:
                found.add((method, base.rsplit("/", 1)[0] + "/" + target))
    return found


def is_unknown_route(status: int, payload) -> bool:
    """The service answers a path or method it does not have with 404 or 400 and a message starting 'Unknown route'."""
    return (
        status in (400, 404) and isinstance(payload, dict) and str(payload.get("error", "")).startswith("Unknown route")
    )


SAMPLE_ID = "abc123"
SAMPLE_TORRENT = "a" * 40


def concrete(path: str) -> str:
    if path.startswith("/v1/grab/"):
        return path.replace("{id}", "1")
    if path.startswith("/v1/torrents/") and "{id}" in path:
        return path.replace("{id}", SAMPLE_TORRENT).replace("{action}", "pause")
    return path.replace("{id}", SAMPLE_ID).replace("{action}", "pause")


class ParserTests(unittest.TestCase):
    def test_several_actions_in_one_cell(self):
        rows = "| `POST /v1/downloads/{id}/pause` · `resume` · `cancel` | x |\n"
        self.assertEqual(
            parse_table(rows),
            {
                ("POST", "/v1/downloads/{id}/pause"),
                ("POST", "/v1/downloads/{id}/resume"),
                ("POST", "/v1/downloads/{id}/cancel"),
            },
        )

    def test_two_methods_in_one_cell_and_query_parts(self):
        rows = "| `GET /v1/torrents/settings` · `PUT /v1/torrents/settings` | x |\n| `GET /v1/history?q=text&limit=50` | y |\n"
        self.assertEqual(
            parse_table(rows),
            {("GET", "/v1/torrents/settings"), ("PUT", "/v1/torrents/settings"), ("GET", "/v1/history")},
        )

    def test_other_lines_are_ignored(self):
        self.assertEqual(parse_table("text `GET /v1/x`\n| Route | Meaning |\n|---|---|\n"), set())

    def test_the_unknown_route_check_can_fail(self):
        self.assertTrue(is_unknown_route(404, {"error": "Unknown route or method"}))
        self.assertFalse(is_unknown_route(404, {"error": "No download has that id"}))
        self.assertFalse(is_unknown_route(200, {"ok": True}))


class DocsMatchCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documented = parse_table(API_MD.read_text("utf-8"))
        # The grabber routes read the app database: use an empty one so no real project is scanned.
        import core.base as base

        cls._dir = tempfile.mkdtemp()
        cls._patch = patch.object(base, "HISTORY_PATH", Path(cls._dir) / "h.json")
        cls._patch.start()

    @classmethod
    def tearDownClass(cls):
        cls._patch.stop()
        shutil.rmtree(cls._dir, True)

    def test_the_table_was_found(self):
        self.assertGreater(len(self.documented), 20)

    def test_every_documented_route_exists(self):
        service = ApiService(FakeBackend(), TOKEN)
        missing = []
        for method, path in sorted(self.documented):
            status, payload = service.handle(method, concrete(path), GOOD, b"{}" if method != "GET" else b"")
            if is_unknown_route(status, payload):
                missing.append(f"{method} {path} -> {status} {payload}")
        self.assertEqual(missing, [], "documented in docs/API.md but the service says it does not exist")

    def test_every_handled_route_is_documented(self):
        undocumented = sorted(HANDLED - self.documented - set(INTERNAL))
        self.assertEqual(undocumented, [], "handled by the service but missing from the table in docs/API.md")

    def test_the_handled_list_has_no_extra_routes(self):
        extra = sorted(self.documented - HANDLED)
        self.assertEqual(extra, [], "documented but not in HANDLED: add it there after checking integration.py")

    def test_a_made_up_route_is_reported_unknown(self):
        service = ApiService(FakeBackend(), TOKEN)
        status, payload = service.handle("GET", "/v1/nope", GOOD, b"")
        self.assertTrue(is_unknown_route(status, payload), (status, json.dumps(payload)))


if __name__ == "__main__":
    unittest.main()
